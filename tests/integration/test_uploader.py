"""Uploader integration tests — the verify chain, failure injection, and the
concurrent-race invariant (PAC-2: never two authoritative objects for one
outbox record)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from tests.conftest import AZURITE_CONNECTION_STRING, raw_page_kwargs

from arachne.config.settings import Settings
from arachne.ingest.uploader import process_record
from arachne.outbox import claim_batch, enqueue_missing
from arachne.outbox.models import IngestionOutboxRow, OutboxStatus
from arachne.storage.fake import FakeStorageClient

OWNER = "worker-a"
RUN_ID = uuid4()


async def _seed(session: AsyncSession, **kwargs) -> IngestionOutboxRow:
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


async def _process(
    session_factory: async_sessionmaker,
    storage: FakeStorageClient,
    settings: Settings,
    row: IngestionOutboxRow,
    *,
    owner: str = OWNER,
) -> str:
    async with session_factory() as session:
        return await process_record(session, storage, settings, row, RUN_ID, owner)


# ---------------------------------------------------------------- happy path


async def test_committed_happy_path_verified_metadata(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async with session_factory() as session:
        await _seed(session, **raw_page_kwargs())
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
    row = claimed[0]
    result = await _process(session_factory, fake_storage, settings, row)
    assert result == "committed"

    # One object at the deterministic path, metadata flipped to verified=true.
    blobs = [
        info
        async for info in fake_storage.list_blobs("raw", "raw/")
    ]
    assert len(blobs) == 1
    blob = blobs[0]
    assert blob.name.startswith("raw/source=test-site/entity=html/ingestion_date=")
    assert blob.name.endswith(f"record_id={row.id}.html.gz")
    assert blob.metadata["verified"] == "true"
    assert blob.metadata["record_id"] == str(row.id)
    assert blob.metadata["raw_pages_id"] == str(row.raw_pages_id)
    assert blob.metadata["entity"] == "html"
    assert blob.metadata["compression"] == "gzip"
    assert blob.metadata["payload_sha256"] == row.payload_sha256

    async with session_factory() as session:
        state = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
    assert state.status == OutboxStatus.COMMITTED.value
    assert state.storage_path == blob.name
    assert state.ingested_at is not None
    assert state.entity == "html"


async def test_empty_body_commits(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async with session_factory() as session:
        await _seed(session, **raw_page_kwargs(body=b""))
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
    assert await _process(session_factory, fake_storage, settings, claimed[0]) == "committed"


# ---------------------------------------------------------------- pre-verify


async def test_corrupt_db_bytes_quarantined_without_any_blob(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    kwargs = raw_page_kwargs(body=b"<html>good</html>")
    corrupted = bytearray(kwargs["body"])
    corrupted[len(corrupted) // 2] ^= 0xFF  # flip deflate payload bits, past the header
    kwargs["body"] = bytes(corrupted)
    async with session_factory() as session:
        await _seed(session, **kwargs)
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
    result = await _process(session_factory, fake_storage, settings, claimed[0])
    assert result == "quarantined"

    assert len(fake_storage.created) == 0  # nothing ever left the box
    async with session_factory() as session:
        state = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
    assert state.status == OutboxStatus.QUARANTINED.value
    assert state.last_error is not None
    # Diagnostic record landed in the quarantine container.
    diags = [
        info async for info in fake_storage.list_blobs("quarantine", "test-site/")
    ]
    assert len(diags) == 1
    assert "stage" not in diags[0].name


# ---------------------------------------------------------------- 409 / ambiguity


async def test_ambiguous_timeout_recovered_via_409_single_blob(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async with session_factory() as session:
        row = await _seed(session, **raw_page_kwargs())

    # First attempt: upload lands, response lost (ambiguous timeout).
    fake_storage.after_write_timeout = lambda container, path: True
    result = await _process(session_factory, fake_storage, settings, row)
    assert result == "retrying"
    assert len(fake_storage.created) == 1

    # Second attempt after the reaper re-arms and re-claims: 409 -> verify
    # existing -> COMMITTED.
    fake_storage.after_write_timeout = None
    async with session_factory() as session:
        await session.execute(
            update(IngestionOutboxRow).values(status=OutboxStatus.PENDING.value)
        )
        await session.commit()
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
    result = await _process(session_factory, fake_storage, settings, claimed[0])
    assert result == "committed"
    assert len(fake_storage.created) == 1  # exactly one authoritative object

    blobs = [info async for info in fake_storage.list_blobs("raw", "raw/")]
    assert len(blobs) == 1
    assert blobs[0].metadata["verified"] == "true"


# ---------------------------------------------------------------- poisoned blob


async def test_poisoned_blob_quarantined_then_rearmed_new_record_id(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async with session_factory() as session:
        await _seed(session, **raw_page_kwargs())
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)

    fake_storage.fail_verify = lambda container, path: True
    result = await _process(session_factory, fake_storage, settings, claimed[0])
    assert result == "quarantined"

    # The poisoned blob remains (never-delete) with verified=false forever.
    blobs = [info async for info in fake_storage.list_blobs("raw", "raw/")]
    assert len(blobs) == 1
    assert blobs[0].metadata["verified"] == "false"

    # Reconciliation re-arms at revision 1 with a NEW record_id (new path).
    async with session_factory() as session:
        assert await enqueue_missing(session) == 1
        rows = (
            await session.execute(
                select(IngestionOutboxRow).order_by(IngestionOutboxRow.revision)
            )
        ).scalars().all()
    assert rows[0].status == OutboxStatus.QUARANTINED.value
    assert rows[1].revision == 1

    fake_storage.fail_verify = None
    async with session_factory() as session:
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
    result = await _process(session_factory, fake_storage, settings, claimed[0])
    assert result == "committed"

    blobs = [info async for info in fake_storage.list_blobs("raw", "raw/")]
    assert len(blobs) == 2
    verified = [b.metadata["verified"] for b in blobs]
    assert sorted(verified) == ["false", "true"]
    good = next(b for b in blobs if b.metadata["verified"] == "true")
    assert good.metadata["record_id"] == str(rows[1].id)
    assert good.metadata["record_id"] != str(rows[0].id)


# ---------------------------------------------------------------- races


async def test_two_workers_one_authoritative_object(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async with session_factory() as session:
        row = await _seed(session, **raw_page_kwargs())
        claimed = await claim_batch(session, owner="worker-a", lease_seconds=60, batch_size=10)
        assert [r.id for r in claimed] == [row.id]
        # A's lease expires mid-upload; B takes over.
        await session.execute(
            update(IngestionOutboxRow).values(
                lease_expires_at=text("now() - interval '1 second'")
            )
        )
        await session.commit()
        from arachne.outbox import reap_stale

        await reap_stale(session)
        b_rows = await claim_batch(session, owner="worker-b", lease_seconds=60, batch_size=10)
        assert [r.id for r in b_rows] == [row.id]

    # A (stale) still completes its upload pipeline; every transition no-ops.
    result_a = await _process(session_factory, fake_storage, settings, row, owner="worker-a")
    assert result_a == "lost_lease"

    result_b = await _process(session_factory, fake_storage, settings, b_rows[0], owner="worker-b")
    assert result_b == "committed"

    blobs = [info async for info in fake_storage.list_blobs("raw", "raw/")]
    assert len(blobs) == 1  # PAC-2 invariant: never two authoritative objects

    async with session_factory() as session:
        state = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
    assert state.status == OutboxStatus.COMMITTED.value
    assert state.lease_owner == "worker-b"


async def test_max_attempts_lands_failed(
    session_factory: async_sessionmaker, fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async with session_factory() as session:
        await _seed(session, **raw_page_kwargs())
        await session.execute(
            update(IngestionOutboxRow).values(attempts=settings.max_attempts - 1)
        )
        await session.commit()
        # Production flow: the claim itself is the final attempt increment.
        claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
    fake_storage.fail_create = lambda container, path: True
    result = await _process(session_factory, fake_storage, settings, claimed[0])
    assert result == "failed"
    async with session_factory() as session:
        state = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
    assert state.status == OutboxStatus.FAILED.value
    assert len(fake_storage.created) == 0


# ---------------------------------------------------------------- real SDK


@pytest.mark.skipif(
    AZURITE_CONNECTION_STRING is None, reason="Azurite not configured"
)
async def test_azurite_conditional_create_and_end_to_end(
    session_factory: async_sessionmaker, settings: Settings, clean_azurite: None
) -> None:
    from arachne.storage.azure import BlobStorageClient

    storage = BlobStorageClient(settings)
    try:
        await storage.check_auth()
        # Conditional create semantics (If-None-Match: *) are the ADR-004 core.
        first = await storage.create_blob(
            "raw", "probe/a", b"x", metadata={"k": "v"}
        )
        second = await storage.create_blob(
            "raw", "probe/a", b"y", metadata={"k": "v2"}
        )
        assert first.created is True
        assert second.created is False  # never overwritten
        props = await storage.get_properties("raw", "probe/a")
        assert props.size == 1
        assert props.metadata == {"k": "v"}

        # Full pipeline against the real SDK.
        async with session_factory() as session:
            await _seed(session, **raw_page_kwargs())
            claimed = await claim_batch(session, owner=OWNER, lease_seconds=60, batch_size=10)
            result = await process_record(session, storage, settings, claimed[0], RUN_ID, OWNER)
        assert result == "committed"
        blobs = [info async for info in storage.list_blobs("raw", "raw/")]
        assert len(blobs) == 1
        assert blobs[0].metadata["verified"] == "true"
        assert blobs[0].size > 0
    finally:
        await storage.close()
