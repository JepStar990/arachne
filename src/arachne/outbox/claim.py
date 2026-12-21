"""Claim semantics for the outbox.

A claim is one transaction that selects due rows ``FOR UPDATE SKIP LOCKED``,
stamps PROCESSING + lease, and commits — it ends BEFORE any network I/O.
Row locks are transaction-scoped, so a crashed worker releases its locks
automatically; the persisted lease is what the reaper resets.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from arachne.outbox.models import IngestionOutboxRow, OutboxStatus


async def claim_batch(
    session: AsyncSession,
    *,
    owner: str,
    lease_seconds: int,
    batch_size: int,
) -> list[IngestionOutboxRow]:
    rows = list(
        (
            await session.execute(
                select(IngestionOutboxRow)
                .where(
                    IngestionOutboxRow.status == OutboxStatus.PENDING.value,
                    or_(
                        IngestionOutboxRow.next_attempt_at.is_(None),
                        IngestionOutboxRow.next_attempt_at <= func.now(),
                    ),
                )
                .order_by(IngestionOutboxRow.created_at, IngestionOutboxRow.raw_pages_id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        await session.rollback()
        return []

    await session.execute(
        update(IngestionOutboxRow)
        .where(IngestionOutboxRow.id.in_([r.id for r in rows]))
        .values(
            status=OutboxStatus.PROCESSING.value,
            lease_owner=owner,
            lease_expires_at=func.now() + timedelta(seconds=lease_seconds),
            attempts=IngestionOutboxRow.attempts + 1,
            next_attempt_at=None,
            last_error=None,
        )
    )
    await session.commit()
    # synchronize_session already applied status/lease_owner/attempts to the
    # in-memory objects (the UPDATE ran through SQLAlchemy, not raw SQL).
    return rows


async def renew_lease(
    session: AsyncSession, *, owner: str, ids: list[UUID], lease_seconds: int
) -> int:
    """Extend the lease — owner-conditional so a stale worker cannot extend
    another worker's lease (review refinement: lease renewal conditional on
    the current lease owner)."""
    result = cast(
        "CursorResult[Any]",
        await session.execute(
            update(IngestionOutboxRow)
            .where(
                IngestionOutboxRow.id.in_(ids),
                IngestionOutboxRow.lease_owner == owner,
                IngestionOutboxRow.status == OutboxStatus.PROCESSING.value,
            )
            .values(lease_expires_at=func.now() + timedelta(seconds=lease_seconds))
        ),
    )
    await session.commit()
    return result.rowcount
