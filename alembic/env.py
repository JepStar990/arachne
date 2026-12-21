"""Alembic environment for arachne.

Arachne migrates tables it owns inside the spiderforge database. The version
table is deliberately renamed (ADR-010) so the two projects never stamp over
each other's migration state.
"""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from arachne.config.settings import Settings

config = context.config

if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", Settings().database_url)

# Arachne owns no ORM metadata worth autogenerating from; migrations are
# hand-written. The metadata passed to context.configure is therefore None.
target_metadata = None


def _configure(connection: Connection | None) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table="arachne_alembic_version",  # ADR-010
        compare_type=True,
    )


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        version_table="arachne_alembic_version",  # ADR-010
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
