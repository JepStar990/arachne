# ADR-004: Immutable object naming — record_id paths, create-only writes

- Status: Accepted
- Date: 2026-12-21

## Context

Raw objects must never be silently replaced or modified downstream. ADLS Gen2 with hierarchical namespace does not support blob versioning, so immutability must come from naming and write discipline rather than version history.

## Decision

Object paths are `raw/source=<slug>/entity=<e>/ingestion_date=<UTC fetched_at date>/record_id=<uuid>.<ext>.gz`, where `record_id` is the outbox row UUID — globally unique, stable across retries and uploader restarts.

- **No `run_id` in the path.** A crash between upload and COMMITTED would otherwise re-upload the same record under a new session path, orphaning a duplicate blob under a never-delete policy. `upload_run_id` appears in metadata and manifests only.
- **Create-only writes** (`If-None-Match: *`): retries can never overwrite an existing object. A 409 means "uploaded — proceed to verify".
- Blob versioning stays OFF (create-only makes it redundant and it would retain accidental writes forever, at cost). Soft delete stays ON (14 days) as the safety net behind the no-delete role.
- No `Content-Encoding` header: the stored bytes are gzip streams, declared as `Content-Type: application/gzip`, so no tooling transparently decompresses and corrupts verification.

## Consequences

- Every retry of the same outbox row targets the same path and is idempotent.
- Poisoned blobs cannot be renamed or overwritten — they are recorded in diagnostics and the retry uses a new record_id (never-delete keeps the bad copy; it is excluded from missing-blob reconciliation as known-bad).
- `ingestion_date` is the UTC date of `fetched_at`, never the local or ingestion date.
