# ADR-009: Backups, defined RPO/RTO, and reconstruction from blob metadata

- Status: Accepted
- Date: 2026-12-21

## Context

The control plane (outbox state, records, crawl state) lives in the local Postgres on the same single disk as everything else. If that disk dies, the payload archive survives in Azure, but the ingestion catalogue must be rebuildable without Postgres.

## Decision

**Reconstruction first, backups second.** Every raw blob carries its complete ingestion record in blob metadata (versioned contract, ADR-013): `metadata_version, record_id, raw_pages_id, idempotency_key, upload_run_id, source, entity, source_url, captured_at, created_at_db, payload_sha256, body_size, blob_size, content_type, compression, scraper_version, uploader_version, schema_version, verified`. Enumerating `raw/` with metadata therefore reconstructs the outbox catalogue with no dependency on Postgres, the manifest writer, or the scraper checkout. The reconstruction runbook (docs/runbooks/reconstruction.md) is the primary disaster-recovery path; the catastrophic test proves it.

**Backups protect the non-derivable remainder** (records, quarantine, crawl_state, site_meta, alembic state):

- **Pre-migration baseline:** one full `pg_dump --format=custom` including `raw_pages`, retained in `control/backups/pre-migration.dump.gz` until the initial backfill is fully reconciled AND a restoration exercise succeeds. This is the gate before local pruning is ever considered.
- **Nightly:** `pg_dump --format=custom --no-owner -T raw_pages` → `control/backups/<date>.dump.gz` (raw_pages excluded — those bytes are the archive's job already; dumping 20 GB nightly would saturate the uplink and re-archive what ADRS already holds). Restoration tests verify the dump retains the outbox, `arachne_alembic_version`, spiderforge's `alembic_version`, and every dependency.
- **RPO/RTO are defined, not assumed.** RPO ≤ 24 h for control-plane metadata (payloads are zero-RPO once `verified=true`). RTO: a restore exercise must complete within the stated window — target ≤ 2 h for the control-plane dump — measured in Phase 6 and recorded; the policy is revisited if the target is missed.

## Consequences

- The catalogue survives a total local disk death without any backup restore; backups narrow the loss to non-derivable operational state.
- Backup retention (35-day rolling window) is deliberately simple (ADR-005) and its adequacy is judged against the RPO/RTO, not against storage cost.
- The external heartbeat (`control/heartbeat/`, checked by a scheduled GitHub Actions job) detects local outages independently of the box.
