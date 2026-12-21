"""The reaper — nothing may stay PROCESSING forever (ADR-003).

A crashed worker leaves rows in PROCESSING with an expired lease. The reaper
returns them to PENDING (attempts were already incremented at claim time, so
the backoff on the next claim grows), and releases RETRYING rows whose
next_attempt_at has come due. Comparisons use the DATABASE clock (func.now()),
never the Python clock.
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import CursorResult, and_, func, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from arachne.outbox.models import IngestionOutboxRow, OutboxStatus


async def reap_stale(session: AsyncSession) -> int:
    result = cast(
        "CursorResult[Any]",
        await session.execute(
            update(IngestionOutboxRow)
            .where(
                or_(
                    and_(
                        IngestionOutboxRow.status == OutboxStatus.PROCESSING.value,
                        IngestionOutboxRow.lease_expires_at < func.now(),
                    ),
                    and_(
                        IngestionOutboxRow.status == OutboxStatus.RETRYING.value,
                        IngestionOutboxRow.next_attempt_at <= func.now(),
                    ),
                )
            )
            .values(
                status=OutboxStatus.PENDING.value,
                lease_owner=None,
                lease_expires_at=None,
            )
        ),
    )
    await session.commit()
    return result.rowcount
