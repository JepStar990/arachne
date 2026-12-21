"""Owner-conditional state transitions (ADR-003 / state machine).

Every transition matches ``id AND lease_owner = :owner``: a stale worker whose
lease was reaped (or taken over) affects zero rows and is told so — its
attempt to mark anything COMMITTED is a no-op.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, func, update
from sqlalchemy.ext.asyncio import AsyncSession

from arachne.outbox.models import IngestionOutboxRow, OutboxStatus

MAX_ATTEMPTS_GUARD = 30


def backoff_delay(attempts: int, *, base_s: float = 5.0, cap_s: float = 3600.0) -> float:
    """Exponential backoff with a cap — deterministic for tests."""
    return min(base_s * (2 ** max(0, attempts - 1)), cap_s)


async def _transition(
    session: AsyncSession,
    *,
    row_id: UUID,
    owner: str,
    to: OutboxStatus,
    **fields: object,
) -> bool:
    result = cast(
        "CursorResult[Any]",
        await session.execute(
            update(IngestionOutboxRow)
            .where(
                IngestionOutboxRow.id == row_id,
                IngestionOutboxRow.lease_owner == owner,
            )
            .values(status=to.value, **fields)
        ),
    )
    await session.commit()
    return result.rowcount == 1


async def mark_uploaded(
    session: AsyncSession,
    *,
    row_id: UUID,
    owner: str,
    storage_path: str,
    etag: str | None,
    entity: str,
    upload_run_id: UUID,
    uploader_version: str | None,
    schema_version: str | None,
) -> bool:
    return await _transition(
        session,
        row_id=row_id,
        owner=owner,
        to=OutboxStatus.UPLOADED,
        storage_path=storage_path,
        etag=etag,
        entity=entity,
        upload_run_id=upload_run_id,
        uploader_version=uploader_version,
        schema_version=schema_version,
    )


async def mark_verified(session: AsyncSession, *, row_id: UUID, owner: str) -> bool:
    return await _transition(session, row_id=row_id, owner=owner, to=OutboxStatus.VERIFIED)


async def mark_committed(session: AsyncSession, *, row_id: UUID, owner: str) -> bool:
    return await _transition(
        session,
        row_id=row_id,
        owner=owner,
        to=OutboxStatus.COMMITTED,
        ingested_at=func.now(),
    )


async def mark_retrying(
    session: AsyncSession, *, row_id: UUID, owner: str, error: str, attempts: int
) -> bool:
    return await _transition(
        session,
        row_id=row_id,
        owner=owner,
        to=OutboxStatus.RETRYING,
        last_error=error[:2000],
        next_attempt_at=func.now() + timedelta(seconds=backoff_delay(attempts)),
        lease_owner=None,
        lease_expires_at=None,
    )


async def mark_failed(
    session: AsyncSession, *, row_id: UUID, owner: str, error: str
) -> bool:
    return await _transition(
        session,
        row_id=row_id,
        owner=owner,
        to=OutboxStatus.FAILED,
        last_error=error[:2000],
        lease_owner=None,
        lease_expires_at=None,
    )


async def mark_quarantined(
    session: AsyncSession, *, row_id: UUID, owner: str, error: str
) -> bool:
    return await _transition(
        session,
        row_id=row_id,
        owner=owner,
        to=OutboxStatus.QUARANTINED,
        last_error=error[:2000],
        lease_owner=None,
        lease_expires_at=None,
    )
