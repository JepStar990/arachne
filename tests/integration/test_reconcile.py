"""run_reconcile's directional scans must come from one archive listing.

Regression test for issue #5: the DB-first scan used to issue a serial
get_properties call per COMMITTED row (302k round-trips in prod). Every
committed path lives under raw/, so the reconstruction listing already
carries the existence answer for both directions.
"""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker
from tests.conftest import raw_page_kwargs

from arachne.config.settings import Settings
from arachne.contracts.metadata import build_blob_metadata
from arachne.outbox.models import IngestionOutboxRow
from arachne.recovery.reconcile import run_reconcile
from arachne.storage.fake import FakeStorageClient


async def _seed_raw_page(session, *, url: str) -> IngestionOutboxRow:
    await session.execute(
        text(
            "INSERT INTO raw_pages (site_slug, url, fetched_at, content_hash,"
            " content_type, body_size, body)"
            " VALUES (:site_slug, :url, :fetched_at, :content_hash, :content_type,"
            " :body_size, :body)"
        ),
        raw_page_kwargs(url=url),
    )
    await session.commit()
    return (
        await session.execute(
            select(IngestionOutboxRow).where(IngestionOutboxRow.source_url == url)
        )
    ).scalars().one()


async def _mark_committed(
    session, row: IngestionOutboxRow, storage_path: str
) -> IngestionOutboxRow:
    await session.execute(
        text(
            "UPDATE ingestion_outbox SET status = 'COMMITTED', storage_path = :p,"
            " entity = 'html' WHERE id = :id"
        ),
        {"p": storage_path, "id": row.id},
    )
    await session.commit()
    await session.refresh(row)  # expire_on_commit=False: reload the UPDATE
    return row


def _blob_metadata(row: IngestionOutboxRow, *, verified: bool) -> dict[str, str]:
    return build_blob_metadata(
        record_id=row.id,
        raw_pages_id=row.raw_pages_id,
        revision=row.revision,
        idempotency_key=row.idempotency_key,
        source=row.source,
        entity=row.entity,
        source_url=row.source_url,
        captured_at=row.captured_at,
        created_at_db=row.created_at,
        payload_sha256=row.payload_sha256,
        body_size=row.body_size,
        content_type=row.content_type,
        upload_run_id=None,
        uploader_version=None,
        schema_version=None,
        verified=verified,
        blob_size=row.body_size,
    )


async def test_reconcile_directional_scans_from_single_listing(
    session_factory: async_sessionmaker,
    fake_storage: FakeStorageClient,
    settings: Settings,
) -> None:
    async with session_factory() as session:
        present = await _seed_raw_page(session, url="https://example.test/present")
        vanished = await _seed_raw_page(session, url="https://example.test/vanished")
        present = await _mark_committed(session, present, "raw/present.json")
        vanished = await _mark_committed(session, vanished, "raw/vanished.json")

    # present.json landed with matching metadata; vanished.json never landed
    # (a never-delete violation); orphan.json landed but has no outbox row.
    await fake_storage.create_blob(
        "raw", "raw/present.json", b"payload",
        metadata=_blob_metadata(present, verified=True),
    )
    orphan_metadata = build_blob_metadata(
        record_id=uuid4(),
        raw_pages_id=999999,
        revision=0,
        idempotency_key="f" * 64,
        source="orphan-site",
        entity="html",
        source_url="https://example.test/orphan",
        captured_at=present.captured_at,
        created_at_db=None,
        payload_sha256="e" * 64,
        body_size=10,
        content_type="text/html",
        upload_run_id=None,
        uploader_version=None,
        schema_version=None,
        verified=False,
        blob_size=10,
    )
    await fake_storage.create_blob(
        "raw", "raw/orphan.json", b"orphan", metadata=orphan_metadata
    )

    # Any per-blob get_properties call is the issue #5 regression: the
    # listing must drive both scans.
    async def no_get_properties(container: str, path: str) -> None:
        raise AssertionError(f"unexpected get_properties({container}, {path})")

    fake_storage.get_properties = no_get_properties

    report = await run_reconcile(
        session_factory, fake_storage, "raw", enqueue=False, rebuild=True
    )

    assert report.missing_outbox_rows == 0
    assert report.committed_rows_checked == 2
    assert report.committed_blobs_missing == ["raw/vanished.json"]
    assert report.archive_objects_checked == 2
    assert report.archive_rows_missing == 1
    assert report.rebuilt == {
        "inserted": 1,
        "pending_for_reverify": 1,  # orphan verified=false re-arms as PENDING
        "incomplete_flagged": 0,
    }

    # The orphan is back in the outbox, ready for the 409-verify path.
    async with session_factory() as session:
        path = (
            await session.execute(
                text(
                    "SELECT storage_path FROM ingestion_outbox"
                    " WHERE raw_pages_id = 999999"
                )
            )
        ).scalar_one()
    assert path == "raw/orphan.json"
