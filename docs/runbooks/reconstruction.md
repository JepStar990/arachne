# Runbook: Reconstruction (disaster recovery, ADR-009)

**When:** the local server's disk died permanently, or the PostgreSQL
catalogue is lost/irreconcilable. The archive (ADLS) is the truth; this
procedure rebuilds the ingestion catalogue from blob metadata alone.

## What is recoverable

| Data | Recovery path |
|---|---|
| Raw payloads | Never-delete ADLS archive (LRS — see ADR-008 for the regional limitation) |
| Ingestion catalogue | Rebuilt from blob metadata via `arachne rebuild` |
| Verified status | `verified=true` metadata; `verified=false` blobs are re-verified by the uploader's 409 path |
| Operational DB (records, crawl_state, quarantine) | The nightly `control/backups/<date>.dump.gz` (RPO ≤ 24 h); restore with `pg_restore` |

The only loss window is captures that never reached VERIFIED before the disk
died — bounded by the outbox catch-up cadence, and accepted in ADR-009.

## Procedure

1. **Provision a replacement machine** and install arachne:
   ```bash
   git clone https://github.com/JepStar990/arachne.git && cd arachne
   uv sync
   ```

2. **Authenticate without the original server's credentials** (ADR-006):
   - Generate a NEW cert credential for the `arachne-uploader-local` app
     registration (portal: App registrations → Certificates & secrets →
     Upload certificate), keep the private key at 0600.
   - Export `ARACHNE_TENANT_ID`, `ARACHNE_CLIENT_ID`, `ARACHNE_CERT_PATH`,
     `ARACHNE_ACCOUNT_URL`. Verify with:
     ```bash
     uv run arachne check-auth   # must print: auth: ok
     ```

3. **Apply the schema** to a fresh spiderforge Postgres:
   ```bash
   ARACHNE_DATABASE_URL=<dsn> uv run arachne migrate
   ```
   (The `raw_pages` table itself is spiderforge's — restore it from a backup
   dump or let spiderforge recreate it; arachne never creates it.)

4. **Reconstruct and rebuild the catalogue**:
   ```bash
   ARACHNE_DATABASE_URL=<dsn> uv run arachne rebuild
   ```
   Output: reconstruction summary (blobs / verified / unverified /
   incomplete_flagged / duplicate_groups) and rebuild counts.

5. **Complete the unverified tail**: rows rebuilt as PENDING from
   `verified=false` blobs are finished automatically — start the uploader and
   its 409-verify path re-verifies each blob and commits it:
   ```bash
   systemctl --user start arachne-uploader
   uv run arachne stats   # watch PENDING drain to COMMITTED
   ```

6. **Identify incomplete metadata**: `incomplete_flagged` blobs are reported,
   never dropped. For each, inspect the blob's metadata in the portal; the
   payload itself is recoverable by path + payload hash. Decide per case
   (usually: repair metadata via the portal or re-ingest from the backup).

7. **Verify payload integrity** end-to-end (spot check): for a sample of
   COMMITTED rows, download the blob and confirm sha256 against
   `payload_sha256` (the rebuild + re-verify path already does this for every
   unverified blob; verified blobs were certified at original commit time).

8. **Resume crawling** on spiderforge; the uploader's create-only idempotency
   prevents duplicate logical records.

## Acceptance

The catastrophic suite (`tests/catastrophic/`) encodes the acceptance
criteria: zero unrecoverable records across the three failure points. Re-run
it against real Azure after any material change:

```bash
pytest tests/catastrophic/ -q
```
