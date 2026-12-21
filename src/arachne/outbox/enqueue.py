"""Outbox enqueue paths (ADR-003).

``enqueue_missing`` is the COMPLETE anti-join — the backfill and periodic
reconciliation path. It finds every raw_pages row without a COMMITTED outbox
row and without an active one, with no checkpoint window, so out-of-order
commits can never be skipped.

Re-arm semantics (ADR-004): a QUARANTINED row re-enqueues as ``revision+1``
with a NEW record_id (the poisoned blob burned its path). COMMITTED and FAILED
rows are never re-armed by reconciliation — FAILED needs operator intervention.

``enqueue_recent`` is the lightweight rolling catch-up for the frequent path:
it bounds the scan to ids above (max outbox raw_pages_id - overlap). It is
explicitly NOT a recovery mechanism — only ``enqueue_missing`` may claim
completeness.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_ACTIVE = "('PENDING','PROCESSING','UPLOADED','VERIFIED','RETRYING')"

_INSERT_SELECT = """
    INSERT INTO ingestion_outbox (
        raw_pages_id, revision, source, source_url, captured_at,
        payload_sha256, body_size, content_type, idempotency_key
    )
    SELECT
        rp.id,
        COALESCE(
            (SELECT MAX(o.revision) FROM ingestion_outbox o WHERE o.raw_pages_id = rp.id),
            -1
        ) + 1,
        rp.site_slug, rp.url, rp.fetched_at,
        rp.content_hash, rp.body_size, rp.content_type,
        encode(
          sha256(convert_to(rp.site_slug || '|' || rp.url || '|' || rp.content_hash, 'UTF8')),
          'hex'
        )
    FROM raw_pages rp
"""

_GUARDS = f"""
    WHERE NOT EXISTS (
        SELECT 1 FROM ingestion_outbox o
        WHERE o.raw_pages_id = rp.id AND o.status = 'COMMITTED'
    )
    AND NOT EXISTS (
        SELECT 1 FROM ingestion_outbox o
        WHERE o.raw_pages_id = rp.id AND o.status IN {_ACTIVE}
    )
    AND NOT EXISTS (
        SELECT 1 FROM ingestion_outbox o
        WHERE o.raw_pages_id = rp.id AND o.status = 'FAILED'
    )
"""

_CONFLICT = """
    ON CONFLICT (raw_pages_id, revision) DO NOTHING
    RETURNING raw_pages_id
"""


async def enqueue_missing(session: AsyncSession, *, limit: int | None = None) -> int:
    """Insert outbox rows for EVERY raw_pages row lacking a terminal-good or
    active outbox row (complete anti-join). QUARANTINED rows re-arm at
    revision+1 with a fresh record_id."""
    sql = _INSERT_SELECT + _GUARDS
    if limit is not None:
        sql += "\n    LIMIT :limit"
    result = await session.execute(
        text(sql + _CONFLICT),
        {"limit": limit} if limit is not None else {},
    )
    await session.commit()
    return len(result.all())


async def enqueue_recent(session: AsyncSession, *, overlap: int = 1000) -> int:
    """Lightweight catch-up above (max known id - overlap). NOT a recovery path."""
    result = await session.execute(
        text(
            _INSERT_SELECT
            + """
    WHERE rp.id > (
        SELECT COALESCE(MAX(raw_pages_id), 0) - :overlap FROM ingestion_outbox
    )
    """
            + _GUARDS.replace("\n    WHERE", "\n    AND", 1)
            + _CONFLICT
        ),
        {"overlap": overlap},
    )
    await session.commit()
    return len(result.all())
