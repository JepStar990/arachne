# ADR-010: Separate alembic version table for arachne migrations

- Status: Accepted
- Date: 2026-12-21

## Context

Arachne owns the `ingestion_outbox` table inside spiderforge's PostgreSQL database. Spiderforge's alembic already stamps that database's `alembic_version` table. Two independent projects sharing one version table would overwrite each other's migration state — a silent schema-management corruption.

## Decision

Arachne's alembic environment uses **`version_table = "arachne_alembic_version"`** (set in `alembic/env.py`, not left to defaults). Spiderforge's migrations and arachne's migrations then share the database without sharing state.

The alternative — shipping arachne's schema as a spiderforge migration — was rejected: it couples the scraper's availability to the landing zone's release cycle, which the trigger design (ADR-003) deliberately avoids.

## Consequences

- `alembic upgrade head` from either project touches only its own version table.
- The backup restore test (ADR-009) must confirm BOTH version tables survive a dump/restore round trip.
- Future arachne migrations must never target tables that spiderforge owns (read-only references only, no FK into `raw_pages` — the outbox references `raw_pages_id` as a plain indexed column).
