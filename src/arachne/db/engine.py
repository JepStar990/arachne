"""Async engine/session factories — mirror of spiderforge.storage.db.

Arachne connects to the spiderforge operational database (it owns the
ingestion_outbox table there; ADR-010). SQLite support exists only for unit
tests of pure logic; the outbox claim/reaper semantics are Postgres-only and
tested against real Postgres.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def build_engine(database_url: str, *, pool_size: int = 5) -> AsyncEngine:
    if database_url.startswith("sqlite"):
        return create_async_engine(database_url)
    # The prod Postgres JIT is broken (llvmjit.so cannot load libLLVM-17);
    # complex plans abort with UndefinedFileError. server_settings applies the
    # session-scoped workaround to every connection — a persistent config
    # change needs operator approval and is deliberately NOT made here.
    return create_async_engine(
        database_url,
        pool_size=pool_size,
        max_overflow=10,
        pool_pre_ping=True,
        connect_args={"server_settings": {"jit": "off"}},
    )


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
