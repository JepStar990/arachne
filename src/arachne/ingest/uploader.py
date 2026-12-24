"""The uploader loop — claim, verify, create-only upload, read-back verify,
COMMITTED (ADR-007 state machine).

Invariants enforced here:
- Pre-upload verify (zero Azure cost) quarantines DB-side corruption before
  anything is written.
- Conditional create; a 409 means "already uploaded, verify the existing
  object" (ambiguous-timeout recovery).
- Read-back verify + transport md5 comparison; the verified flag flips in
  metadata BEFORE the DB row commits.
- Every transition is owner-conditional: a worker whose lease was reaped or
  taken over is a no-op.
- The startup guard accepts spiderforge raw retention only in the
  outbox-aware mode (ADR-014): days>0 without the mode flag still refuses
  to start, since blind fetched_at deletes would destroy un-archived pages.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID, uuid4

from sqlalchemy import Column, DateTime, Integer, LargeBinary, MetaData, String, Table, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from arachne import __version__ as ARACHNE_VERSION
from arachne.config.settings import Settings
from arachne.contracts.metadata import build_blob_metadata
from arachne.ingest.entity import ENTITY_EXTENSION, entity_from_content_type
from arachne.ingest.manifest import ManifestWriter
from arachne.ingest.verifier import verify_gzip_bytes, verify_gzip_stream
from arachne.monitoring.logging import get_logger
from arachne.outbox import (
    claim_batch,
    enqueue_recent,
    mark_committed,
    mark_failed,
    mark_quarantined,
    mark_retrying,
    mark_uploaded,
    mark_verified,
    reap_stale,
    renew_lease,
)
from arachne.outbox.models import IngestionOutboxRow
from arachne.storage.base import StorageClient

log = get_logger("uploader")

MANIFEST_SCHEMA_VERSION = "1"
RETENTION_GUARD_ENV = "SPIDERFORGE_RAW_RETENTION_DAYS"
RETENTION_MODE_ENV = "SPIDERFORGE_RAW_RETENTION_MODE"
OUTBOX_AWARE_MODE = "outbox_aware"

# spiderforge's raw_pages, reflected (not owned) by arachne — read-only.
_raw_pages_table = Table(
    "raw_pages",
    MetaData(),
    Column("id", Integer, primary_key=True),
    Column("site_slug", String(64)),
    Column("url", String(2048)),
    Column("fetched_at", DateTime(timezone=True)),
    Column("content_hash", String(64)),
    Column("content_type", String(128)),
    Column("body_size", Integer),
    Column("body", LargeBinary),
    Column("created_at", DateTime(timezone=True)),
)


def assert_retention_safe() -> None:
    """ADR-014 startup guard: spiderforge raw retention may run while
    arachne is live only when it is outbox-aware — deleting solely pages
    whose outbox row is COMMITTED. The env pair is the contract (arachne
    cannot inspect spiderforge's code version); days>0 without the mode
    still means blind deletes, so it refuses to start."""
    value = os.environ.get(RETENTION_GUARD_ENV)
    if value in (None, "", "0"):
        if value is None:
            log.warning(
                "retention.guard.unverified",
                message=f"{RETENTION_GUARD_ENV} is not set; spiderforge default is 0 — "
                "verify it stays disabled",
            )
        return
    if os.environ.get(RETENTION_MODE_ENV) == OUTBOX_AWARE_MODE:
        log.info(
            "retention.guard.passed",
            mode=OUTBOX_AWARE_MODE,
            days=value,
        )
        return
    raise RuntimeError(
        f"refusing to start: {RETENTION_GUARD_ENV}={value!r} requires "
        f"{RETENTION_MODE_ENV}={OUTBOX_AWARE_MODE!r} — unguarded spiderforge "
        "retention would delete raw pages before they are archived"
    )


def build_raw_path(source: str, entity: str, captured_at: datetime, record_id: UUID) -> str:
    ext = ENTITY_EXTENSION[entity]
    date = captured_at.astimezone(UTC).date().isoformat()
    return f"raw/source={source}/entity={entity}/ingestion_date={date}/record_id={record_id}.{ext}"


async def _fetch_raw_page(
    session: AsyncSession, raw_pages_id: int
) -> tuple[bytes, str, int, str | None] | None:
    row = (
        await session.execute(
            select(
                _raw_pages_table.c.body,
                _raw_pages_table.c.content_hash,
                _raw_pages_table.c.body_size,
                _raw_pages_table.c.content_type,
            ).where(_raw_pages_table.c.id == raw_pages_id)
        )
    ).first()
    if row is None:
        return None
    body, content_hash, body_size, content_type = row
    return body, content_hash, body_size, content_type


async def _write_diagnostic(
    storage: StorageClient,
    container_quarantine: str,
    *,
    source: str,
    record_id: UUID,
    raw_pages_id: int,
    reason: str,
    details: dict[str, object],
) -> None:
    diagnostic = {
        "record_id": str(record_id),
        "raw_pages_id": raw_pages_id,
        "source": source,
        "reason": reason,
        "diagnosed_at": datetime.now(UTC).isoformat(),
        "details": details,
    }
    await storage.write_blob(
        container_quarantine,
        f"{source}/record_id={record_id}.json",
        json.dumps(diagnostic, sort_keys=True).encode(),
        content_type="application/json",
    )


async def process_record(
    session: AsyncSession,
    storage: StorageClient,
    settings: Settings,
    row: IngestionOutboxRow,
    upload_run_id: UUID,
    owner: str,
) -> str:
    """Drive one outbox row through the verify-upload-verify-commit chain."""
    raw = await _fetch_raw_page(session, row.raw_pages_id)
    if raw is None:
        if row.storage_path:
            # DR path (ADR-009): the archive is self-certifying — the local
            # raw page is gone, but the row carries the hash and size and the
            # blob carries the metadata. Verify the existing object directly.
            return await _verify_existing_and_commit(
                session, storage, settings, row, owner, row.storage_path, pre_md5=None
            )
        await mark_failed(session, row_id=row.id, owner=owner, error="raw_pages row missing")
        return "failed"
    body, content_hash, body_size, content_type = raw

    # 1. Pre-upload verify — zero Azure cost, catches DB-side corruption.
    pre = verify_gzip_bytes(body, expected_sha256=content_hash, expected_size=body_size)
    if not pre.ok:
        reason = pre.failure or "pre-upload verify failed"
        await _write_diagnostic(
            storage,
            settings.container_quarantine,
            source=row.source,
            record_id=row.id,
            raw_pages_id=row.raw_pages_id,
            reason=reason,
            details={
                "stage": "pre_upload",
                "expected_sha256": content_hash,
                "actual_sha256": pre.sha256,
                "expected_size": body_size,
                "actual_size": pre.size,
            },
        )
        await mark_quarantined(session, row_id=row.id, owner=owner, error=reason)
        return "quarantined"

    entity = entity_from_content_type(content_type)
    path = build_raw_path(row.source, entity, row.captured_at, row.id)
    blob_size = len(body)
    metadata = build_blob_metadata(
        record_id=row.id,
        raw_pages_id=row.raw_pages_id,
        revision=row.revision,
        idempotency_key=row.idempotency_key,
        source=row.source,
        entity=entity,
        source_url=row.source_url,
        captured_at=row.captured_at,
        created_at_db=row.created_at,
        payload_sha256=content_hash,
        body_size=body_size,
        content_type=content_type,
        upload_run_id=upload_run_id,
        uploader_version=ARACHNE_VERSION,
        schema_version=MANIFEST_SCHEMA_VERSION,
        verified=False,
        blob_size=blob_size,
    )

    # 2. Lease refreshed before network I/O; claim transactions never span it.
    await renew_lease(session, owner=owner, ids=[row.id], lease_seconds=settings.lease_duration_s)

    # 3. Conditional create (If-None-Match: *).
    try:
        created = await storage.create_blob(
            settings.container_raw, path, body, metadata=metadata
        )
        if created.created:
            created_etag = created.etag
        else:
            # 409: an earlier attempt already landed the object (ambiguous timeout).
            props = await storage.get_properties(settings.container_raw, path)
            created_etag = props.etag
    except Exception as exc:
        return await _retry_or_fail(session, row, owner, settings, f"create failed: {exc}")

    if not await mark_uploaded(
        session,
        row_id=row.id,
        owner=owner,
        storage_path=path,
        etag=created_etag,
        entity=entity,
        upload_run_id=upload_run_id,
        uploader_version=ARACHNE_VERSION,
        schema_version=MANIFEST_SCHEMA_VERSION,
    ):
        return "lost_lease"

    return await _verify_existing_and_commit(
        session, storage, settings, row, owner, path,
        pre_md5=pre.md5, blob_size=blob_size, entity=entity,
    )


async def _verify_existing_and_commit(
    session: AsyncSession,
    storage: StorageClient,
    settings: Settings,
    row: IngestionOutboxRow,
    owner: str,
    path: str,
    *,
    pre_md5: str | None,
    blob_size: int | None = None,
    entity: str | None = None,
) -> str:
    """Steps 4-5 of ADR-007, shared by the normal and the DR paths: read-back
    verify the object at ``path``, flip verified=true, then commit. With no
    local bytes (DR), md5 transport comparison is skipped; sha256 + length
    still fully certify the payload."""
    try:
        verify = await verify_gzip_stream(
            storage.download_blob(settings.container_raw, path),
            expected_sha256=row.payload_sha256,
            expected_size=row.body_size,
        )
    except Exception as exc:
        return await _retry_or_fail(session, row, owner, settings, f"read-back failed: {exc}")

    if not verify.ok or (pre_md5 is not None and verify.md5 != pre_md5):
        reason = verify.failure or (
            f"transport integrity: md5 {verify.md5} != pre-upload md5 {pre_md5}"
        )
        await _write_diagnostic(
            storage,
            settings.container_quarantine,
            source=row.source,
            record_id=row.id,
            raw_pages_id=row.raw_pages_id,
            reason=reason,
            details={
                "stage": "read_back",
                "expected_sha256": row.payload_sha256,
                "actual_sha256": verify.sha256,
                "expected_size": row.body_size,
                "actual_size": verify.size,
                "storage_path": path,
            },
        )
        await mark_quarantined(session, row_id=row.id, owner=owner, error=reason)
        return "quarantined"

    if blob_size is None:
        props = await storage.get_properties(settings.container_raw, path)
        blob_size = props.size

    # 5. verified=true metadata BEFORE the DB commit (two-phase flag, ADR-007).
    verified_metadata = build_blob_metadata(
        record_id=row.id,
        raw_pages_id=row.raw_pages_id,
        revision=row.revision,
        idempotency_key=row.idempotency_key,
        source=row.source,
        entity=entity or row.entity or "other",
        source_url=row.source_url,
        captured_at=row.captured_at,
        created_at_db=row.created_at,
        payload_sha256=row.payload_sha256,
        body_size=row.body_size,
        content_type=row.content_type,
        upload_run_id=row.upload_run_id,
        uploader_version=ARACHNE_VERSION,
        schema_version=MANIFEST_SCHEMA_VERSION,
        verified=True,
        blob_size=blob_size,
    )
    await storage.set_metadata(settings.container_raw, path, verified_metadata)

    if not await mark_verified(session, row_id=row.id, owner=owner):
        return "lost_lease"
    if not await mark_committed(session, row_id=row.id, owner=owner):
        return "lost_lease"

    log.info("record.committed", record_id=str(row.id), source=row.source, storage_path=path)
    return "committed"


async def _retry_or_fail(
    session: AsyncSession,
    row: IngestionOutboxRow,
    owner: str,
    settings: Settings,
    error: str,
) -> str:
    if row.attempts >= settings.max_attempts:
        await mark_failed(session, row_id=row.id, owner=owner, error=error)
        return "failed"
    await mark_retrying(session, row_id=row.id, owner=owner, error=error, attempts=row.attempts)
    return "retrying"


async def _heartbeat(storage: StorageClient, settings: Settings, worker: str) -> None:
    payload = json.dumps(
        {
            "worker": worker,
            "hostname": socket.gethostname(),
            "at": datetime.now(UTC).isoformat(),
        },
        sort_keys=True,
    ).encode()
    await storage.write_blob(
        settings.container_control,
        f"heartbeat/{socket.gethostname()}.json",
        payload,
        content_type="application/json",
    )


async def _heartbeat_if_due(
    storage: StorageClient,
    settings: Settings,
    worker: str,
    last_heartbeat: float,
) -> float:
    """Write a heartbeat once the cadence has elapsed (ADR-009).

    Never raises: the heartbeat is monitoring plumbing, not the pipeline, so
    a transient storage error must not kill the uploader loop (issue #6).
    The external check flags the staleness that follows.
    """
    if monotonic() - last_heartbeat <= settings.heartbeat_interval_s:
        return last_heartbeat
    try:
        await _heartbeat(storage, settings, worker)
    except Exception:
        log.warning("heartbeat.failed", worker=worker)
    return monotonic()


async def run_uploader(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageClient,
) -> None:
    """The uploader loop: reap, catch up, claim, process, manifest, heartbeat."""
    assert_retention_safe()
    worker = f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex[:6]}"
    upload_run_id = uuid4()
    manifest = ManifestWriter(
        storage,
        settings.container_manifests,
        upload_run_id,
        flush_records=settings.manifest_flush_records,
        flush_interval_s=settings.manifest_flush_interval_s,
    )
    semaphore = asyncio.Semaphore(settings.uploader_concurrency)
    last_heartbeat = 0.0
    log.info("uploader.start", worker=worker, upload_run_id=str(upload_run_id))
    try:
        while True:
            async with session_factory() as session:
                await reap_stale(session)
                await enqueue_recent(session, overlap=1000)
                rows = await claim_batch(
                    session,
                    owner=worker,
                    lease_seconds=settings.lease_duration_s,
                    batch_size=settings.batch_size,
                )
            if not rows:
                # An idle queue must not stop the heartbeat (issue #6):
                # the external check reads staleness as a server outage.
                last_heartbeat = await _heartbeat_if_due(
                    storage, settings, worker, last_heartbeat
                )
                await asyncio.sleep(settings.poll_interval_s)
                continue

            async def one(row: IngestionOutboxRow) -> None:
                async with semaphore, session_factory() as session:
                    result = await process_record(
                        session, storage, settings, row, upload_run_id, worker
                    )
                    if result != "committed":
                        log.info(
                            "record.processed",
                            record_id=str(row.id),
                            result=result,
                            attempts=row.attempts,
                        )

            await asyncio.gather(*(one(row) for row in rows))
            await manifest.flush()

            last_heartbeat = await _heartbeat_if_due(
                storage, settings, worker, last_heartbeat
            )
    finally:
        await manifest.compact()
