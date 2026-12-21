"""Rebuild the outbox from a reconstruction (the DR path, ADR-009).

Each complete catalogue entry becomes one outbox row, preserving the ORIGINAL
record_id, revision, provenance and hashes. A verified blob rebuilds directly
as COMMITTED; an unverified blob rebuilds as PENDING so the normal uploader
409-verify path completes it — resume without duplicate logical records is
exactly the uploader's idempotent retry, no special-casing needed.

Postgres-only (the outbox lives in the spiderforge database).
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from arachne.recovery.catalogue import ReconstructionReport

_INSERT = """
    INSERT INTO ingestion_outbox (
        id, raw_pages_id, revision, source, entity, source_url, captured_at,
        created_at, payload_sha256, body_size, content_type, scraper_version,
        uploader_version, schema_version, idempotency_key, status, storage_path,
        ingested_at
    )
    VALUES (
        :id, :raw_pages_id, :revision, :source, :entity, :source_url, :captured_at,
        :created_at, :payload_sha256, :body_size, :content_type, :scraper_version,
        :uploader_version, :schema_version, :idempotency_key, :status, :storage_path,
        :ingested_at
    )
    ON CONFLICT (raw_pages_id, revision) DO NOTHING
    RETURNING raw_pages_id
"""


async def rebuild_outbox(
    session: AsyncSession, report: ReconstructionReport
) -> dict[str, int]:
    """Insert every complete entry; report what was inserted, re-armed as
    PENDING (unverified), and left flagged (incomplete metadata)."""
    inserted = 0
    pending_for_reverify = 0
    incomplete = 0
    for entry in report.entries:
        if entry.metadata is None or entry.issues:
            incomplete += 1
            continue
        meta = entry.metadata
        status = "COMMITTED" if meta.verified else "PENDING"
        result = await session.execute(
            text(_INSERT),
            {
                "id": meta.record_id,
                "raw_pages_id": meta.raw_pages_id,
                "revision": meta.revision,
                "source": meta.source,
                "entity": meta.entity,
                "source_url": meta.source_url,
                "captured_at": meta.captured_at,
                "created_at": meta.created_at_db or meta.captured_at,
                "payload_sha256": meta.payload_sha256,
                "body_size": meta.body_size,
                "content_type": meta.content_type,
                "scraper_version": meta.scraper_version,
                "uploader_version": meta.uploader_version,
                "schema_version": meta.schema_version,
                "idempotency_key": meta.idempotency_key,
                "status": status,
                "storage_path": entry.storage_path,
                "ingested_at": meta.created_at_db or meta.captured_at,
            },
        )
        if result.first() is not None:
            inserted += 1
            if not meta.verified:
                pending_for_reverify += 1
    await session.commit()
    return {
        "inserted": inserted,
        "pending_for_reverify": pending_for_reverify,
        "incomplete_flagged": incomplete,
    }
