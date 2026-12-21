# Runbook: Reconciliation (daily, ADR-003/ADR-009)

**When:** daily (systemd timer `arachne-reconcile.timer`), and after any
suspected outage. The command reports drift in BOTH directions and never
silently fixes anything except the enqueue pass.

```bash
uv run arachne reconcile
# with rebuild of archive-side orphans:
uv run arachne reconcile --rebuild
# report only (no inserts of any kind):
uv run arachne reconcile --no-enqueue
```

## The three scans and how to read them

| Output line | Meaning | Action |
|---|---|---|
| `raw_pages without any outbox row` | (a) anti-join gap — every raw page must have an outbox row | `enqueued` should match; if it stays > 0, the trigger is disabled/missing (check migration) |
| `committed blobs MISSING from archive` | (b) **never-delete violation** — a COMMITTED row's object is gone | **Alarm-grade.** Investigate immediately: soft-delete window (14 d) may allow recovery; check role/lock drift (ADR-006) |
| `archive rows missing from outbox` | (c) archive objects with no catalogue row (crash windows, manual restores) | `--rebuild` re-inserts them from metadata; verified blobs come back COMMITTED, unverified come back PENDING for re-verify |
| `metadata:` summary | Blob metadata health (complete/unverified/incomplete/duplicates) | Unverified > 0 for long = uploader stalled mid-verify; incomplete_flagged needs per-blob review |
| `duplicate_groups` | Same idempotency_key on multiple blobs | Expected: a poisoned revision 0 beside a committed revision 1. Two VERIFIED blobs for one key = anomaly, investigate |

## Never-delete violation response

1. Confirm with `az storage`/portal that the blob is truly absent (not just a
   transient HEAD failure — re-run reconcile once).
2. Check the storage account: soft-delete (14 d) can restore accidental
   deletions; verify the `CanNotDelete` lock and the no-delete custom role
   are intact (ADR-006/ADR-012).
3. If unrecoverable: the row is quarantined (`--quarantine` via SQL or the
   uploader re-verify) and the payload re-ingested if the local raw page
   still exists; otherwise record the loss and revisit WORM (ADR-012).

## RPO/RTO checkpoints (ADR-009)

- Backups: `control/backups/<date>.dump.gz` nightly; the 35-day window is an
  operating assumption — verify a dump restores within the ≤ 2 h RTO target
  at least once per quarter and record the measured time.
- The restore must contain `ingestion_outbox`, `arachne_alembic_version` AND
  spiderforge's `alembic_version` (ADR-010).
