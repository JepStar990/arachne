"""Shared fixtures.

Postgres: a dedicated ``arachne_test`` database with spiderforge's raw_pages
shape (minimal mirror of its migration, so the trigger has a real table) plus
arachne's own migrations at head. Tables are truncated between tests.

Azurite: optional — enabled when ARACHNE_AZURITE_CONNECTION_STRING is set
(locally via npx azurite, in CI via the service container). Storage tests
that need the real SDK conditionally skip; the FakeStorageClient covers the
deterministic failure-injection scenarios everywhere.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from arachne.config.settings import Settings
from arachne.storage.fake import FakeStorageClient

TEST_DB_URL = "postgresql+asyncpg://spiderforge:spiderforge@localhost:5432/arachne_test"
ADMIN_DB_URL = "postgresql+asyncpg://spiderforge:spiderforge@localhost:5432/postgres"
REPO_ROOT = Path(__file__).resolve().parent.parent

AZURITE_CONNECTION_STRING = os.environ.get("ARACHNE_AZURITE_CONNECTION_STRING")

#: Minimal mirror of spiderforge's raw_pages (migration 5b1c9d2e8a4f) — the
#: columns the trigger and uploader read. Arachne never owns this table.
RAW_PAGES_DDL = """
CREATE TABLE IF NOT EXISTS raw_pages (
    id BIGSERIAL PRIMARY KEY,
    site_slug VARCHAR(64) NOT NULL,
    url VARCHAR(2048) NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL,
    content_hash VARCHAR(64) NOT NULL,
    content_type VARCHAR(128),
    body_size INTEGER NOT NULL,
    body BYTEA NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_raw_page_version UNIQUE (url, content_hash)
)
"""


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def db_ready() -> AsyncEngine:
    admin = create_async_engine(ADMIN_DB_URL, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        exists = await conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = 'arachne_test'")
        )
        if not exists:
            await conn.execute(text("CREATE DATABASE arachne_test"))
    await admin.dispose()

    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.execute(text(RAW_PAGES_DDL))
        # Mirror the migration's downgrade so a leftover trigger from a
        # previous session can never break the upgrade.
        await conn.execute(
            text("DROP TRIGGER IF EXISTS arachne_raw_pages_ingestion ON raw_pages")
        )
        await conn.execute(text("DROP FUNCTION IF EXISTS arachne_outbox_insert()"))
        await conn.execute(text("DROP TABLE IF EXISTS ingestion_outbox CASCADE"))
        await conn.execute(text("DROP TABLE IF EXISTS arachne_alembic_version CASCADE"))
    await engine.dispose()

    _alembic("upgrade", "head")
    engine = create_async_engine(TEST_DB_URL, pool_size=10)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(loop_scope="session")
async def session_factory(db_ready: AsyncEngine) -> async_sessionmaker:
    async with db_ready.begin() as conn:
        await conn.execute(text("TRUNCATE ingestion_outbox, raw_pages RESTART IDENTITY"))
    factory = async_sessionmaker(db_ready, expire_on_commit=False)
    yield factory


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url=TEST_DB_URL,
        azurite_connection_string=AZURITE_CONNECTION_STRING,
    )


@pytest.fixture
def fake_storage() -> FakeStorageClient:
    return FakeStorageClient()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def azurite_service():
    if not AZURITE_CONNECTION_STRING:
        pytest.skip("Azurite not configured (set ARACHNE_AZURITE_CONNECTION_STRING)")
    from azure.storage.blob.aio import BlobServiceClient

    service = BlobServiceClient.from_connection_string(AZURITE_CONNECTION_STRING)
    for name in ("raw", "quarantine", "manifests", "control"):
        container = service.get_container_client(name)
        if not await container.exists():
            await container.create_container()
    yield service
    await service.close()


@pytest_asyncio.fixture(loop_scope="session")
async def clean_azurite(azurite_service) -> None:
    for name in ("raw", "quarantine", "manifests", "control"):
        container = azurite_service.get_container_client(name)
        async for blob in container.list_blobs():
            await container.delete_blob(blob.name)


def _alembic(*args: str) -> None:
    """Run alembic in a subprocess: its env.py calls asyncio.run, which
    cannot run inside pytest's already-running loop."""
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(REPO_ROOT / "alembic.ini"), *args],
        cwd=REPO_ROOT,
        env={**os.environ, "ARACHNE_DATABASE_URL": TEST_DB_URL},
        check=True,
        capture_output=True,
    )


def raw_page_kwargs(
    *,
    site: str = "test-site",
    url: str = "https://example.test/page",
    body: bytes = b"<html><body>hello</body></html>",
    content_type: str = "text/html",
    fetched_at: datetime | None = None,
) -> dict:
    """gzip the body and compute the hash exactly as spiderforge does."""
    return {
        "site_slug": site,
        "url": url,
        "fetched_at": fetched_at or datetime.now(UTC),
        "content_hash": hashlib.sha256(body).hexdigest(),
        "content_type": content_type,
        "body_size": len(body),
        "body": gzip.compress(body),
    }
