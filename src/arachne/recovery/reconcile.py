"""Full reconciliation (Phase 3): three scans, DB-first AND blob-first.

(a) complete anti-join — raw_pages rows lacking any outbox row (re-arms
    QUARANTINED at revision+1; COMMITTED/FAILED never re-arm),
(b) DB-first — COMMITTED rows whose storage_path object is missing from the
    archive (a never-delete violation; alarm-grade drift),
(c) blob-first — archive objects with no matching outbox row (rebuildable
    via the DR path, --rebuild).

The daily run detects missing records in both directions; nothing is silently
"fixed" — drift is reported and only --rebuild inserts.

One archive listing serves both directional scans. Every committed path is
under raw/ (build_raw_path), so (b) is the set difference between committed
paths and listed names — not a serial get_properties round-trip per row,
which stopped scaling past ~300k committed rows (issue #5).

The DB snapshots come BEFORE the listing (issue #9): the uploader commits
concurrently with the daily scan, and a row committed during the listing
window has its blob uploaded after the snapshot — reading it back later as
a missing blob would be a false never-delete alarm. The blob-first key set
is read before AND after the listing and unioned, so mid-listing commits
never read as orphans either.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from arachne.outbox import enqueue_missing
from arachne.recovery.catalogue import reconstruct
from arachne.recovery.rebuild import rebuild_outbox
from arachne.storage.base import StorageClient


@dataclass
class ReconciliationReport:
    missing_outbox_rows: int
    enqueued: int
    committed_rows_checked: int
    committed_blobs_missing: list[str]  # never-delete violations
    archive_objects_checked: int
    archive_rows_missing: int
    rebuilt: dict[str, int]
    metadata_summary: dict[str, int]


async def run_reconcile(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageClient,
    container_raw: str,
    *,
    enqueue: bool = True,
    rebuild: bool = False,
) -> ReconciliationReport:
    # DB snapshots BEFORE the listing: a row committed while the listing
    # runs is not checked at all (its blob landed before its commit, so any
    # row committed before this snapshot is guaranteed to be in the listing).
    async with session_factory() as session:
        # (a) complete anti-join
        missing = int(
            (
                await session.execute(
                    text(
                        "SELECT count(*) FROM raw_pages rp WHERE NOT EXISTS ("
                        "SELECT 1 FROM ingestion_outbox o WHERE o.raw_pages_id = rp.id)"
                    )
                )
            ).scalar_one()
        )
        enqueued = await enqueue_missing(session) if enqueue and missing else 0
        committed_paths = [
            row[0]
            for row in (
                await session.execute(
                    text(
                        "SELECT storage_path FROM ingestion_outbox"
                        " WHERE status = 'COMMITTED' AND storage_path IS NOT NULL"
                    )
                )
            ).all()
        ]
        known_pre = {
            (row[0], row[1])
            for row in (
                await session.execute(
                    text("SELECT raw_pages_id, revision FROM ingestion_outbox")
                )
            ).all()
        }

    # The archive listing drives both (b) and (c); see module docstring.
    report = await reconstruct(storage, container_raw)
    archive_paths = {entry.storage_path for entry in report.entries}

    # Union with a post-listing snapshot so mid-listing commits never read
    # as orphan blobs in (c).
    async with session_factory() as session:
        known_post = {
            (row[0], row[1])
            for row in (
                await session.execute(
                    text("SELECT raw_pages_id, revision FROM ingestion_outbox")
                )
            ).all()
        }
    known = known_pre | known_post

    # (b) DB-first: every COMMITTED row must have its object present.
    missing_blobs = [path for path in committed_paths if path not in archive_paths]

    # (c) blob-first: archive objects with no matching outbox row.
    blob_keys: set[tuple[int, int]] = {
        (e.metadata.raw_pages_id, e.metadata.revision)
        for e in report.entries
        if e.metadata is not None and not e.issues
    }
    missing_keys = blob_keys - known
    rebuilt = {"inserted": 0, "pending_for_reverify": 0, "incomplete_flagged": 0}
    if rebuild and missing_keys:
        subset = [
            e
            for e in report.entries
            if e.metadata is not None
            and not e.issues
            and (e.metadata.raw_pages_id, e.metadata.revision) in missing_keys
        ]
        from arachne.recovery.catalogue import ReconstructionReport

        async with session_factory() as session:
            rebuilt = await rebuild_outbox(session, ReconstructionReport(entries=subset))

    return ReconciliationReport(
        missing_outbox_rows=missing,
        enqueued=enqueued,
        committed_rows_checked=len(committed_paths),
        committed_blobs_missing=missing_blobs,
        archive_objects_checked=len(report.entries),
        archive_rows_missing=len(missing_keys),
        rebuilt=rebuilt,
        metadata_summary=report.summarize(),
    )
