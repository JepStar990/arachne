"""The catastrophic failure test (approved plan, Phase 3).

Scenario: the local server's disk dies permanently. A replacement machine
must authenticate to Azure, enumerate all committed raw objects, recover
their provenance, reconstruct the PostgreSQL ingestion catalogue, verify
payload integrity, identify incomplete metadata, and resume ingestion
without duplicate logical records. Acceptance: zero unrecoverable records.

Three failure points are exercised:
1. during upload (blob never landed),
2. after upload but before COMMITTED (blob exists, verified=false, DB dead),
3. after COMMITTED but before manifest append (blob verified=true, no
   manifest, DB dead).

DB death is simulated by truncating ingestion_outbox — the replacement
machine's outbox starts empty while the archive holds the truth.
"""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker
from tests.conftest import raw_page_kwargs

from arachne.config.settings import Settings
from arachne.ingest.uploader import process_record
from arachne.outbox import claim_batch, reap_stale
from arachne.outbox.models import IngestionOutboxRow, OutboxStatus
from arachne.recovery.catalogue import reconstruct
from arachne.recovery.rebuild import rebuild_outbox
from arachne.storage.fake import FakeStorageClient

OWNER = "replacement-worker"


async def _seed(session, **kwargs) -> IngestionOutboxRow:
    await session.execute(
        text(
            "INSERT INTO raw_pages (site_slug, url, fetched_at, content_hash,"
            " content_type, body_size, body)"
            " VALUES (:site_slug, :url, :fetched_at, :content_hash, :content_type,"
            " :body_size, :body)"
        ),
        kwargs,
    )
    await session.commit()
    return (
        await session.execute(select(IngestionOutboxRow))
    ).scalars().one()


async def _simulate_db_death(session) -> None:
    """The replacement machine's outbox: empty, raw_pages gone too."""
    await session.execute(text("TRUNCATE ingestion_outbox, raw_pages"))
    await session.commit()


# ---------------------------------------------------------------- 1. during upload


async def test_failure_during_upload_recovers_via_outbox(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async with session_factory() as session:
        await _seed(session, **raw_page_kwargs())
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)

    fake_storage.fail_create = lambda container, path: True
    async with session_factory() as session:
        result = await process_record(
            session, fake_storage, settings, claimed[0], uuid4(), OWNER
        )
    assert result == "retrying"
    assert len(fake_storage.created) == 0  # nothing ever landed

    # DB-side recovery: the backoff elapses (fast-forwarded), the reaper
    # re-arms, and the retry succeeds. Zero loss.
    fake_storage.fail_create = None
    async with session_factory() as session:
        await session.execute(
            text("UPDATE ingestion_outbox SET next_attempt_at = now() - interval '1 second'")
        )
        await session.commit()
        await reap_stale(session)
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
        result = await process_record(
            session, fake_storage, settings, claimed[0], uuid4(), OWNER
        )
    assert result == "committed"
    blobs = [info async for info in fake_storage.list_blobs("raw", "raw/")]
    assert len(blobs) == 1
    assert blobs[0].metadata["verified"] == "true"


# ------------------------------------------------ 2. after upload, before COMMITTED


async def test_db_dies_after_upload_before_commit_zero_loss(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async with session_factory() as session:
        await _seed(session, **raw_page_kwargs(url="https://example.test/b"))
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
    # Upload lands, response lost: blob exists with verified=false, row RETRYING.
    fake_storage.after_write_timeout = lambda container, path: True
    async with session_factory() as session:
        result = await process_record(
            session, fake_storage, settings, claimed[0], uuid4(), OWNER
        )
    assert result == "retrying"
    fake_storage.after_write_timeout = None
    blobs = [info async for info in fake_storage.list_blobs("raw", "raw/")]
    assert len(blobs) == 1
    assert blobs[0].metadata["verified"] == "false"

    # The disk dies permanently. A replacement machine starts from scratch.
    async with session_factory() as session:
        await _simulate_db_death(session)

    # Reconstruction from blob metadata alone: catalogue complete, one
    # unverified object needing re-verification.
    report = await reconstruct(fake_storage, "raw")
    assert report.summarize() == {
        "blobs": 1,
        "complete": 1,
        "verified": 0,
        "unverified": 1,
        "incomplete_flagged": 0,
        "duplicate_groups": 0,
    }

    # Rebuild re-arms it as PENDING; the uploader's 409-verify path completes
    # it without creating a second object.
    async with session_factory() as session:
        rebuilt = await rebuild_outbox(session, report)
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
        result = await process_record(
            session, fake_storage, settings, claimed[0], uuid4(), OWNER
        )
    assert rebuilt == {"inserted": 1, "pending_for_reverify": 1, "incomplete_flagged": 0}
    assert result == "committed"
    blobs = [info async for info in fake_storage.list_blobs("raw", "raw/")]
    assert len(blobs) == 1  # no duplicate authoritative object
    assert blobs[0].metadata["verified"] == "true"

    async with session_factory() as session:
        row = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
    assert row.status == OutboxStatus.COMMITTED.value
    assert row.source_url == "https://example.test/b"


# --------------------------------------------- 3. after COMMITTED, before manifest


async def test_db_dies_after_commit_before_manifest_zero_loss(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    kwargs = raw_page_kwargs(url="https://example.test/c", site="provenance-site")
    async with session_factory() as session:
        await _seed(session, **kwargs)
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
        original = claimed[0]
        result = await process_record(
            session, fake_storage, settings, original, uuid4(), OWNER
        )
    assert result == "committed"
    # No manifest was ever appended (manifests are derived indexes).
    manifests = [info async for info in fake_storage.list_blobs("manifests", "")]
    assert manifests == []

    async with session_factory() as session:
        await _simulate_db_death(session)

    report = await reconstruct(fake_storage, "raw")
    assert report.summarize()["verified"] == 1
    async with session_factory() as session:
        rebuilt = await rebuild_outbox(session, report)
    assert rebuilt["inserted"] == 1
    assert rebuilt["pending_for_reverify"] == 0

    # Provenance survives exactly: original record_id, revision, hashes, URL.
    async with session_factory() as session:
        row = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
    assert row.id == original.id
    assert row.raw_pages_id == original.raw_pages_id
    assert row.revision == original.revision
    assert row.source == "provenance-site"
    assert row.source_url == kwargs["url"]
    assert row.payload_sha256 == kwargs["content_hash"]
    assert row.body_size == kwargs["body_size"]
    assert row.idempotency_key == original.idempotency_key
    assert row.status == OutboxStatus.COMMITTED.value
    assert row.storage_path is not None


# ---------------------------------------------------------------- 4. idempotent resume


async def test_rebuild_twice_inserts_once(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async with session_factory() as session:
        await _seed(session, **raw_page_kwargs())
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
        await process_record(session, fake_storage, settings, claimed[0], uuid4(), OWNER)
        await _simulate_db_death(session)

    report = await reconstruct(fake_storage, "raw")
    async with session_factory() as session:
        first = await rebuild_outbox(session, report)
        second = await rebuild_outbox(session, report)
    assert first["inserted"] == 1
    assert second["inserted"] == 0  # resume without duplicate logical records


# ---------------------------------------------------------------- hdi folders


async def test_reconstruction_skips_hdi_isfolder_markers(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient
) -> None:
    """ADLS Gen2 creates hdi_isfolder marker blobs for directories; they are
    namespace plumbing and must never pollute the catalogue (found live during
    the first reconciliation)."""
    await fake_storage.create_blob(
        "raw", "raw/source=x/", b"", metadata={"hdi_isfolder": "true"}
    )
    report = await reconstruct(fake_storage, "raw")
    assert report.summarize()["blobs"] == 0
    assert report.summarize()["incomplete_flagged"] == 0


# ---------------------------------------------------------------- 5. metadata fuzzing


async def test_incomplete_metadata_flagged_never_dropped(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    """ADR-013: absent/malformed/unexpected fields are reported; recovery
    never crashes and never silently drops the blob."""
    from datetime import UTC, datetime

    from arachne.contracts.metadata import build_blob_metadata
    from arachne.ingest.uploader import build_raw_path

    record_id = uuid4()
    good = build_blob_metadata(
        record_id=record_id,
        raw_pages_id=1,
        revision=0,
        idempotency_key="a" * 64,
        source="s",
        entity="html",
        source_url="https://example.test/f",
        captured_at=datetime(2026, 12, 21, tzinfo=UTC),
        created_at_db=None,
        payload_sha256="b" * 64,
        body_size=1,
        content_type="text/html",
        upload_run_id=None,
        uploader_version="0.1.0",
        schema_version="1",
        verified=True,
        blob_size=1,
    )
    path = build_raw_path("s", "html", datetime(2026, 12, 21, tzinfo=UTC), record_id)
    await fake_storage.create_blob("raw", path, b"\x1f\x8b", metadata=good)

    # Missing required field.
    broken_missing = {k: v for k, v in good.items() if k != "payload_sha256"}
    await fake_storage.create_blob(
        "raw", path.replace("record_id=", "x/record_id="), b"\x1f\x8b",
        metadata=broken_missing,
    )
    # Malformed field.
    broken_malformed = dict(good)
    broken_malformed["body_size"] = "banana"
    await fake_storage.create_blob(
        "raw", path.replace("record_id=", "y/record_id="), b"\x1f\x8b",
        metadata=broken_malformed,
    )
    # Unknown version.
    broken_version = dict(good)
    broken_version["metadata_version"] = "99"
    await fake_storage.create_blob(
        "raw", path.replace("record_id=", "z/record_id="), b"\x1f\x8b",
        metadata=broken_version,
    )

    report = await reconstruct(fake_storage, "raw")
    assert report.summarize()["blobs"] == 4
    assert report.summarize()["complete"] == 1
    assert report.summarize()["incomplete_flagged"] == 3
    async with session_factory() as session:
        rebuilt = await rebuild_outbox(session, report)
    assert rebuilt["inserted"] == 1
    assert rebuilt["incomplete_flagged"] == 3
