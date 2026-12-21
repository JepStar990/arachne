"""The arachne CLI — offload spiderforge raw pages to a durable landing zone.

Subcommands follow the spiderforge idiom: argparse subparsers, each wired to
a ``cmd_*`` function. Command bodies land per phase: Phase 2 ships migrate,
upload, backfill, stats, check-auth and the reconciliation skeleton.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
from pathlib import Path
from typing import NoReturn

from arachne import __version__
from arachne.config.settings import Settings

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _fail(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def cmd_version(_: argparse.Namespace) -> None:
    print(__version__)


def cmd_migrate(args: argparse.Namespace) -> None:
    """Apply arachne migrations to the spiderforge database (ADR-010)."""
    from alembic import command as alembic_command
    from alembic.config import Config

    from arachne.config.settings import Settings

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", Settings().database_url)
    alembic_command.upgrade(cfg, "head")
    print("migrated: arachne schema at head")


def cmd_upload(args: argparse.Namespace) -> None:
    """Run the outbox uploader loop (foreground; systemd unit wraps this)."""
    from arachne.config.settings import Settings
    from arachne.db import build_engine, build_session_factory
    from arachne.ingest.uploader import run_uploader
    from arachne.monitoring.logging import setup_logging
    from arachne.storage.azure import BlobStorageClient

    settings = Settings()
    setup_logging(settings.log_level)

    async def run() -> None:
        engine = build_engine(settings.database_url)
        storage = BlobStorageClient(settings)
        try:
            await run_uploader(settings, build_session_factory(engine), storage)
        finally:
            await storage.close()
            await engine.dispose()

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())


def cmd_backfill(args: argparse.Namespace) -> None:
    """Complete anti-join enqueue of historical raw_pages (ADR-003)."""
    from sqlalchemy import text

    from arachne.config.settings import Settings
    from arachne.db import build_engine, build_session_factory
    from arachne.outbox import enqueue_missing

    settings = Settings()
    engine = build_engine(settings.database_url)

    async def run() -> None:
        try:
            async with build_session_factory(engine)() as session:
                if args.dry_run:
                    total = (
                        await session.execute(
                            text(
                                "SELECT count(*) FROM raw_pages rp WHERE NOT EXISTS ("
                                "SELECT 1 FROM ingestion_outbox o WHERE o.raw_pages_id = rp.id)"
                            )
                        )
                    ).scalar_one()
                    print(f"dry-run: {total} raw_pages rows would be enqueued")
                    return
                enqueued = await enqueue_missing(session, limit=args.limit)
                print(f"enqueued: {enqueued}")
        finally:
            await engine.dispose()

    asyncio.run(run())


def cmd_stats(_: argparse.Namespace) -> None:
    """Outbox operational statistics (observability without new services)."""
    from sqlalchemy import text

    from arachne.config.settings import Settings
    from arachne.db import build_engine, build_session_factory

    settings = Settings()
    engine = build_engine(settings.database_url)

    QUERIES = [
        (
            "by status",
            "SELECT status, count(*) FROM ingestion_outbox GROUP BY status ORDER BY 2 DESC",
        ),
        (
            "pending backlog",
            "SELECT count(*) FROM ingestion_outbox WHERE status IN ('PENDING','RETRYING')",
        ),
        (
            "committed 24h",
            "SELECT count(*), pg_size_pretty(sum(body_size)) FROM ingestion_outbox"
            " WHERE status='COMMITTED' AND ingested_at > now() - interval '24 hours'",
        ),
        (
            "failures 24h",
            "SELECT count(*) FROM ingestion_outbox WHERE status IN ('FAILED','QUARANTINED')"
            " AND created_at > now() - interval '24 hours'",
        ),
        (
            "attempts>1 24h",
            "SELECT count(*) FROM ingestion_outbox"
            " WHERE attempts > 1 AND created_at > now() - interval '24 hours'",
        ),
    ]

    async def run() -> None:
        try:
            async with build_session_factory(engine)() as session:
                for label, sql in QUERIES:
                    rows = (await session.execute(text(sql))).all()
                    print(f"{label}:")
                    for row in rows:
                        print(f"  {', '.join(str(v) for v in row)}")
        finally:
            await engine.dispose()

    asyncio.run(run())


def cmd_check_auth(_: argparse.Namespace) -> None:
    """Acquire an Azure token and ping storage (cert-expiry alarm)."""
    from arachne.config.settings import Settings
    from arachne.storage.azure import BlobStorageClient

    settings = Settings()

    async def run() -> None:
        storage = BlobStorageClient(settings)
        try:
            await storage.check_auth()
            print("auth: ok")
        finally:
            await storage.close()

    asyncio.run(run())


def cmd_reconcile(args: argparse.Namespace) -> None:
    """Full reconciliation: anti-join, DB-first blob checks, blob-first
    orphan scan (Phase 3)."""
    from arachne.config.settings import Settings
    from arachne.db import build_engine, build_session_factory
    from arachne.recovery.reconcile import run_reconcile
    from arachne.storage.azure import BlobStorageClient

    settings = Settings()
    engine = build_engine(settings.database_url)

    async def run() -> None:
        storage = BlobStorageClient(settings)
        try:
            report = await run_reconcile(
                build_session_factory(engine),
                storage,
                settings.container_raw,
                enqueue=not _flag(args, "no-enqueue"),
                rebuild=_flag(args, "rebuild"),
            )
            print(f"raw_pages without any outbox row: {report.missing_outbox_rows}")
            print(f"enqueued: {report.enqueued}")
            print(f"committed rows checked: {report.committed_rows_checked}")
            print(f"committed blobs MISSING from archive: {len(report.committed_blobs_missing)}")
            for path in report.committed_blobs_missing:
                print(f"  MISSING: {path}")
            print(f"archive objects checked: {report.archive_objects_checked}")
            print(f"archive rows missing from outbox: {report.archive_rows_missing}")
            print(f"rebuilt: {report.rebuilt}")
            print(f"metadata: {report.metadata_summary}")
        finally:
            await storage.close()
            await engine.dispose()

    asyncio.run(run())


def cmd_rebuild(_: argparse.Namespace) -> None:
    """DR runbook entry point: reconstruct the catalogue from blob metadata
    alone and rebuild the outbox (ADR-009)."""
    from arachne.config.settings import Settings
    from arachne.db import build_engine, build_session_factory
    from arachne.recovery.catalogue import reconstruct
    from arachne.recovery.rebuild import rebuild_outbox
    from arachne.storage.azure import BlobStorageClient

    settings = Settings()
    engine = build_engine(settings.database_url)

    async def run() -> None:
        storage = BlobStorageClient(settings)
        try:
            report = await reconstruct(storage, settings.container_raw)
            print(f"reconstruction: {report.summarize()}")
            async with build_session_factory(engine)() as session:
                rebuilt = await rebuild_outbox(session, report)
            print(f"rebuilt: {rebuilt}")
        finally:
            await storage.close()
            await engine.dispose()

    asyncio.run(run())


def _flag(args: argparse.Namespace, name: str) -> bool:
    return bool(getattr(args, name.replace("-", "_"), False))


def cmd_compact_manifests(_: argparse.Namespace) -> None:
    _fail("compact-manifests lands in Phase 3")


def cmd_backup_db(args: argparse.Namespace) -> None:
    """Control-plane backup (ADR-009): pg_dump excluding raw_pages (the
    archive already holds those bytes) into control/backups/, uploaded with
    the uploader identity.

    --pre-migration is the ONE-TIME baseline INCLUDING raw_pages (~20 GB on
    this box): it streams to Azure via the operator's az CLI session instead
    of RAM, and is retained until the initial backfill is reconciled and a
    restoration exercise passes."""
    import os
    import subprocess
    import tempfile
    from datetime import UTC, datetime
    from urllib.parse import urlsplit

    from arachne.config.settings import Settings
    from arachne.storage.azure import BlobStorageClient

    settings = Settings()
    parts = urlsplit(settings.database_url)
    dsn = f"postgresql://{parts.netloc}{parts.path}"

    with tempfile.NamedTemporaryFile(suffix=".dump", delete=False) as handle:
        target = handle.name
    try:
        env = dict(os.environ)
        if settings.pg_lib_path:
            env["LD_LIBRARY_PATH"] = settings.pg_lib_path
        command = [
            settings.pg_dump_path,
            "--format=custom",
            "--no-owner",
            "--no-acl",
        ]
        if not _flag(args, "pre-migration"):
            command.append("--exclude-table=raw_pages")
        command += ["--dbname", dsn, "--file", target]
        subprocess.run(command, check=True, env=env, capture_output=True)

        if _flag(args, "pre-migration"):
            # Streams from disk with the UPLOADER identity (which holds the
            # create/write data role). The operator session only has Blob Data
            # READER on the data account, so az CLI uploads get 403.
            asyncio.run(_stream_premigration(settings, target))
            print("backed up: control/backups/pre-migration.dump (streamed)")
            return

        with open(target, "rb") as dump:
            data = dump.read()

        async def run() -> None:
            storage = BlobStorageClient(settings)
            try:
                name = f"{datetime.now(UTC).date().isoformat()}.dump"
                await storage.write_blob(
                    settings.container_control,
                    f"backups/{name}",
                    data,
                    content_type="application/octet-stream",
                )
                print(f"backed up: control/backups/{name} ({len(data)} bytes)")
            finally:
                await storage.close()

        asyncio.run(run())
    finally:
        os.unlink(target)


async def _stream_premigration(settings: Settings, path: str) -> None:
    """Stream the ~20 GB baseline dump to Azure with the uploader identity —
    the sync SDK runs in a worker thread, reading the file in chunks so the
    dump is never materialized in RAM."""

    def _upload() -> None:
        from azure.identity import CertificateCredential
        from azure.storage.blob import BlobServiceClient

        credential = CertificateCredential(
            tenant_id=settings.tenant_id or "",
            client_id=settings.client_id or "",
            certificate_path=str(settings.cert_path) if settings.cert_path else "",
        )
        service = BlobServiceClient(
            account_url=settings.account_url or "", credential=credential
        )
        try:
            blob = service.get_blob_client(
                container=settings.container_control,
                blob="backups/pre-migration.dump",
            )
            with open(path, "rb") as dump:
                blob.upload_blob(
                    dump,
                    overwrite=False,
                    max_concurrency=2,
                    content_type="application/octet-stream",
                )
        finally:
            service.close()
            credential.close()

    await asyncio.to_thread(_upload)


def cmd_prune(_: argparse.Namespace) -> None:
    _fail(
        "prune is gated behind Phase 7 operational handover — local raw_pages "
        "retention is deliberately untouched until the archive is reconciled "
        "and the restoration exercise has passed"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arachne", description="Durable raw data landing zone for spiderforge"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.metavar = "command"

    p_version = sub.add_parser("version", help="print the arachne version")
    p_version.set_defaults(func=cmd_version)

    p_migrate = sub.add_parser(
        "migrate", help="apply arachne migrations to the spiderforge database"
    )
    p_migrate.set_defaults(func=cmd_migrate)

    p_upload = sub.add_parser("upload", help="run the outbox uploader loop")
    p_upload.set_defaults(func=cmd_upload)

    p_backfill = sub.add_parser("backfill", help="enqueue historical raw_pages into the outbox")
    p_backfill.add_argument("--limit", type=int, default=None, help="cap rows enqueued per run")
    p_backfill.add_argument("--dry-run", action="store_true", help="report without enqueueing")
    p_backfill.set_defaults(func=cmd_backfill)

    p_stats = sub.add_parser("stats", help="outbox backlog, throughput and failure statistics")
    p_stats.set_defaults(func=cmd_stats)

    p_check = sub.add_parser("check-auth", help="acquire an Azure token and ping storage")
    p_check.set_defaults(func=cmd_check_auth)

    p_reconcile = sub.add_parser(
        "reconcile", help="full reconciliation: anti-join, DB-first, blob-first scans"
    )
    p_reconcile.add_argument("--no-enqueue", action="store_true", help="report only, never insert")
    p_reconcile.add_argument(
        "--rebuild", action="store_true", help="rebuild missing outbox rows from the archive"
    )
    p_reconcile.set_defaults(func=cmd_reconcile)

    p_rebuild = sub.add_parser(
        "rebuild", help="DR runbook: reconstruct the outbox from blob metadata alone"
    )
    p_rebuild.set_defaults(func=cmd_rebuild)

    p_compact = sub.add_parser(
        "compact-manifests", help="close active manifests into compacted block blobs"
    )
    p_compact.set_defaults(func=cmd_compact_manifests)

    p_backup = sub.add_parser(
        "backup-db", help="pg_dump the control plane into the control container"
    )
    p_backup.add_argument(
        "--pre-migration", action="store_true", help="full dump including raw_pages"
    )
    p_backup.set_defaults(func=cmd_backup_db)

    p_prune = sub.add_parser(
        "prune", help="delete locally retained raw_pages whose archive copy is COMMITTED"
    )
    p_prune.set_defaults(func=cmd_prune)

    return parser


def cli() -> None:
    parser = build_parser()
    args = parser.parse_args()
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        raise SystemExit(1)
    func(args)


if __name__ == "__main__":
    cli()
