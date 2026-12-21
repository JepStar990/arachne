"""Outbox integration tests — Postgres only (SKIP LOCKED, leases, trigger).

These are the Production Acceptance Condition 2/5 suites: the trigger must
survive real concurrent inserts and rollbacks, and claim/reaper semantics are
only real against Postgres.
"""

from __future__ import annotations

import asyncio
import hashlib

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from tests.conftest import _alembic, raw_page_kwargs

from arachne.outbox import (
    claim_batch,
    enqueue_missing,
    enqueue_recent,
    mark_committed,
    reap_stale,
    renew_lease,
)
from arachne.outbox.models import IngestionOutboxRow, OutboxStatus

OWNER_A = "worker-a"
OWNER_B = "worker-b"


async def _insert_raw_page(session: AsyncSession, **kwargs) -> int:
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
    return int((await session.execute(text("SELECT max(id) FROM raw_pages"))).scalar_one())


async def _count(session: AsyncSession, sql: str) -> int:
    return int((await session.execute(text(sql))).scalar_one())


async def _disable_trigger(session: AsyncSession) -> None:
    await session.execute(
        text("ALTER TABLE raw_pages DISABLE TRIGGER arachne_raw_pages_ingestion")
    )
    await session.commit()


async def _enable_trigger(session: AsyncSession) -> None:
    await session.execute(
        text("ALTER TABLE raw_pages ENABLE TRIGGER arachne_raw_pages_ingestion")
    )
    await session.commit()


# ---------------------------------------------------------------- trigger


async def test_trigger_emits_pending_row(session_factory: async_sessionmaker) -> None:
    kwargs = raw_page_kwargs()
    async with session_factory() as session:
        await _insert_raw_page(session, **kwargs)
        row = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
    assert row.status == OutboxStatus.PENDING.value
    assert row.raw_pages_id == 1
    assert row.source == kwargs["site_slug"]
    assert row.source_url == kwargs["url"]
    assert row.payload_sha256 == kwargs["content_hash"]
    assert row.body_size == kwargs["body_size"]
    assert row.captured_at == kwargs["fetched_at"]
    assert row.entity is None  # resolved by the uploader (single source of truth)
    assert row.revision == 0
    expected_key = hashlib.sha256(
        f"{kwargs['site_slug']}|{kwargs['url']}|{kwargs['content_hash']}".encode()
    ).hexdigest()
    assert row.idempotency_key == expected_key


async def test_trigger_rollback_removes_outbox_row(session_factory: async_sessionmaker) -> None:
    # Emission is atomic with the source row (ADR-003): a rolled-back insert
    # must leave no outbox row behind.
    async with session_factory() as session:
        await session.execute(
            text(
                "INSERT INTO raw_pages (site_slug, url, fetched_at, content_hash,"
                " body_size, body) VALUES ('rollback-site', 'https://example.test/r',"
                " now(), '0' || repeat('a', 63), 1, '\\x00'::bytea)"
            )
        )
        await session.rollback()
        assert await _count(session, "SELECT count(*) FROM ingestion_outbox") == 0
        assert await _count(session, "SELECT count(*) FROM raw_pages") == 0


async def test_trigger_concurrent_inserts_one_row_each(session_factory: async_sessionmaker) -> None:
    # spiderforge inserts concurrently (worker_concurrency=10); every insert
    # must produce exactly one outbox row.
    async def insert_one(index: int) -> None:
        async with session_factory() as session:
            await _insert_raw_page(
                session, **raw_page_kwargs(url=f"https://example.test/c/{index}")
            )

    await asyncio.gather(*(insert_one(i) for i in range(10)))
    async with session_factory() as session:
        assert await _count(session, "SELECT count(*) FROM raw_pages") == 10
        assert await _count(session, "SELECT count(*) FROM ingestion_outbox") == 10


async def test_trigger_never_aborts_spiderforge_insert(session_factory: async_sessionmaker) -> None:
    # A pre-existing outbox row with the same (raw_pages_id, revision) is a
    # conflict the trigger swallows (ADR-003): the raw_pages insert succeeds.
    kwargs = raw_page_kwargs()
    async with session_factory() as session:
        await _insert_raw_page(session, **kwargs)
        # Pre-create the conflicting outbox row for the NEXT raw page id.
        await session.execute(
            text(
                "INSERT INTO ingestion_outbox (raw_pages_id, revision, source, source_url,"
                " captured_at, payload_sha256, body_size, idempotency_key)"
                " VALUES (2, 0, 'pre', 'https://example.test/pre', now(),"
                " '1' || repeat('a', 63), 1, '2' || repeat('b', 63))"
            )
        )
        await session.commit()
        await _insert_raw_page(session, **raw_page_kwargs(url="https://example.test/new"))
        assert await _count(session, "SELECT count(*) FROM raw_pages") == 2
        # The conflicting row survived untouched; no duplicate for raw page 2.
        assert await _count(
            session, "SELECT count(*) FROM ingestion_outbox WHERE raw_pages_id = 2"
        ) == 1


# ---------------------------------------------------------------- enqueue


async def test_enqueue_missing_finds_out_of_order_commits(
    session_factory: async_sessionmaker,
) -> None:
    # Out-of-order commit visibility (high worker concurrency) must not be a
    # blind spot: the complete anti-join has no checkpoint window. The trigger
    # is disabled so enqueue_missing has work to do.
    async with session_factory() as session:
        await _disable_trigger(session)
        try:
            await _insert_raw_page(session, **raw_page_kwargs(url="https://example.test/b"))
            assert await enqueue_missing(session) == 1
            await _insert_raw_page(session, **raw_page_kwargs(url="https://example.test/a"))
            assert await enqueue_missing(session) == 1
            assert await enqueue_missing(session) == 0  # idempotent
            assert await _count(session, "SELECT count(*) FROM ingestion_outbox") == 2
        finally:
            await _enable_trigger(session)


async def test_enqueue_rearms_quarantined_with_new_record_id(
    session_factory: async_sessionmaker,
) -> None:
    # ADR-004: a QUARANTINED row re-arms at revision+1 with a NEW record_id —
    # the poisoned blob burned its path.
    async with session_factory() as session:
        await _insert_raw_page(session, **raw_page_kwargs())
        await session.execute(
            update(IngestionOutboxRow).values(status=OutboxStatus.QUARANTINED.value)
        )
        await session.commit()
        assert await enqueue_missing(session) == 1
        rows = (
            await session.execute(
                select(IngestionOutboxRow).order_by(IngestionOutboxRow.revision)
            )
        ).scalars().all()
    assert len(rows) == 2
    assert rows[0].revision == 0 and rows[0].status == OutboxStatus.QUARANTINED.value
    assert rows[1].revision == 1 and rows[1].status == OutboxStatus.PENDING.value
    assert rows[1].id != rows[0].id
    assert rows[1].idempotency_key == rows[0].idempotency_key


async def test_enqueue_never_rearms_committed_or_failed(
    session_factory: async_sessionmaker,
) -> None:
    async with session_factory() as session:
        await _insert_raw_page(session, **raw_page_kwargs(url="https://example.test/ok"))
        await _insert_raw_page(session, **raw_page_kwargs(url="https://example.test/bad"))
        await session.execute(
            update(IngestionOutboxRow)
            .where(IngestionOutboxRow.raw_pages_id == 1)
            .values(status=OutboxStatus.COMMITTED.value)
        )
        await session.execute(
            update(IngestionOutboxRow)
            .where(IngestionOutboxRow.raw_pages_id == 2)
            .values(status=OutboxStatus.FAILED.value)
        )
        await session.commit()
        assert await enqueue_missing(session) == 0


async def test_enqueue_recent_window_only_touches_new_ids(
    session_factory: async_sessionmaker,
) -> None:
    async with session_factory() as session:
        await _disable_trigger(session)
        try:
            await _insert_raw_page(session, **raw_page_kwargs(url="https://example.test/old"))
            assert await enqueue_recent(session, overlap=0) == 1
            await _insert_raw_page(session, **raw_page_kwargs(url="https://example.test/new"))
            assert await enqueue_recent(session, overlap=1000) == 1
        finally:
            await _enable_trigger(session)


# ---------------------------------------------------------------- claim/reaper


async def test_claim_skip_locked_never_double_claims(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        for i in range(5):
            await _insert_raw_page(session, **raw_page_kwargs(url=f"https://example.test/s/{i}"))

    async with session_factory() as s1, session_factory() as s2:
        a_rows = await claim_batch(s1, owner=OWNER_A, lease_seconds=60, batch_size=10)
        b_rows = await claim_batch(s2, owner=OWNER_B, lease_seconds=60, batch_size=10)

    a_ids = {r.id for r in a_rows}
    b_ids = {r.id for r in b_rows}
    assert len(a_rows) == 5
    assert b_rows == []
    assert a_ids.isdisjoint(b_ids)

    async with session_factory() as session:
        statuses = (
            await session.execute(
                select(IngestionOutboxRow.status, IngestionOutboxRow.lease_owner)
            )
        ).all()
    assert {(s, o) for s, o in statuses} == {(OutboxStatus.PROCESSING.value, OWNER_A)}


async def test_claim_increments_attempts_and_clears_backoff(
    session_factory: async_sessionmaker,
) -> None:
    async with session_factory() as session:
        await _insert_raw_page(session, **raw_page_kwargs())
        await session.execute(
            update(IngestionOutboxRow).values(
                attempts=3,
                next_attempt_at=text("now() - interval '1 second'"),  # due
            )
        )
        await session.commit()
        rows = await claim_batch(session, owner=OWNER_A, lease_seconds=60, batch_size=10)
    assert len(rows) == 1
    assert rows[0].attempts == 4
    assert rows[0].next_attempt_at is None


async def test_reaper_resets_expired_leases(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        await _insert_raw_page(session, **raw_page_kwargs())
        await claim_batch(session, owner=OWNER_A, lease_seconds=60, batch_size=10)
        await session.execute(
            update(IngestionOutboxRow).values(
                lease_expires_at=text("now() - interval '1 second'")
            )
        )
        await session.commit()
        assert await reap_stale(session) == 1
        row = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
    assert row.status == OutboxStatus.PENDING.value
    assert row.lease_owner is None
    assert row.lease_expires_at is None


async def test_reaper_releases_due_retrying(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        await _insert_raw_page(session, **raw_page_kwargs())
        await session.execute(
            update(IngestionOutboxRow).values(
                status=OutboxStatus.RETRYING.value,
                next_attempt_at=text("now() - interval '1 second'"),
            )
        )
        await session.commit()
        assert await reap_stale(session) == 1


async def test_transition_and_renewal_are_owner_conditional(
    session_factory: async_sessionmaker,
) -> None:
    async with session_factory() as session:
        await _insert_raw_page(session, **raw_page_kwargs())
        rows = await claim_batch(session, owner=OWNER_A, lease_seconds=60, batch_size=10)
        row_id = rows[0].id
        # Another worker cannot renew A's lease.
        assert await renew_lease(session, owner=OWNER_B, ids=[row_id], lease_seconds=600) == 0
        # Another worker cannot commit A's row.
        assert not await mark_committed(session, row_id=row_id, owner=OWNER_B)
        row = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
        assert row.status == OutboxStatus.PROCESSING.value
        # A can.
        assert await renew_lease(session, owner=OWNER_A, ids=[row_id], lease_seconds=600) == 1
        assert await mark_committed(session, row_id=row_id, owner=OWNER_A)


async def test_stale_worker_race_after_lease_takeover(session_factory: async_sessionmaker) -> None:
    # PAC-2 core scenario: A's lease expires mid-upload; B takes over; A's
    # later transition must be a no-op and B must win exactly once.
    async with session_factory() as session:
        await _insert_raw_page(session, **raw_page_kwargs())
        a_rows = await claim_batch(session, owner=OWNER_A, lease_seconds=60, batch_size=10)
        row_id = a_rows[0].id
        # Lease expires while A is "mid-upload".
        await session.execute(
            update(IngestionOutboxRow).values(
                lease_expires_at=text("now() - interval '1 second'")
            )
        )
        await session.commit()
        await reap_stale(session)
        b_rows = await claim_batch(session, owner=OWNER_B, lease_seconds=60, batch_size=10)
        assert [r.id for r in b_rows] == [row_id]
        # A's stale transition is a no-op.
        assert not await mark_committed(session, row_id=row_id, owner=OWNER_A)
        # B commits.
        assert await mark_committed(session, row_id=row_id, owner=OWNER_B)
        row = (
            await session.execute(select(IngestionOutboxRow))
        ).scalars().one()
    assert row.status == OutboxStatus.COMMITTED.value
    assert row.lease_owner == OWNER_B


# ---------------------------------------------------------------- migration


async def test_migration_downgrade_upgrade_roundtrip(session_factory: async_sessionmaker) -> None:
    # PAC-5: a clean downgrade removes trigger + function + table; a re-upgrade
    # restores them (raw_pages itself is spiderforge's and untouched).
    _alembic("downgrade", "base")
    async with session_factory() as session:
        assert await _count(
            session,
            "SELECT count(*) FROM pg_tables WHERE tablename = 'ingestion_outbox'",
        ) == 0
        assert await _count(
            session,
            "SELECT count(*) FROM pg_trigger WHERE tgname = 'arachne_raw_pages_ingestion'",
        ) == 0
    _alembic("upgrade", "head")
    async with session_factory() as session:
        assert await _count(
            session,
            "SELECT count(*) FROM pg_tables WHERE tablename = 'ingestion_outbox'",
        ) == 1
        # The trigger works again after re-upgrade.
        await _insert_raw_page(session, **raw_page_kwargs())
        assert await _count(session, "SELECT count(*) FROM ingestion_outbox") == 1
