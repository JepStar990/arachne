# ADR-003: Trigger-based outbox emission + complete anti-join reconciliation

- Status: Accepted
- Date: 2026-12-21

## Context

Every `raw_pages` insert must eventually become an archived object, with no data loss. The classic transactional-outbox pattern writes the outbox row in the same transaction as the business row; the alternative considered was a consumer-side catch-up scan with a monotonic-id checkpoint. Spiderforge inserts raw pages concurrently (`worker_concurrency=10`) and will not be modified by this project.

## Decision

**AFTER INSERT trigger on `raw_pages`** inserts the outbox row in the same transaction (`ON CONFLICT (raw_pages_id) DO NOTHING`). Emission is atomic with the source row, requires zero spiderforge code changes (DDL-only migration), and cannot miss rows regardless of commit order.

A consumer-side catch-up scan remains, but with a **complete anti-join** rather than a checkpoint window:

```sql
INSERT INTO ingestion_outbox (...)
SELECT ... FROM raw_pages rp
WHERE NOT EXISTS (SELECT 1 FROM ingestion_outbox o WHERE o.raw_pages_id = rp.id)
ON CONFLICT (raw_pages_id) DO NOTHING;
```

Why the complete anti-join: a checkpoint-based scan (`id > MAX(outbox.raw_pages_id) - window`) has a blind spot — a row committed out of order just behind the watermark is never enqueued. With the unique index on `raw_pages_id`, the full anti-join costs milliseconds at 277k rows and is correct by construction. The rolling window is retained only as a frequent lightweight catch-up, never as the recovery mechanism.

## Consequences

- The trigger adds a small per-insert cost to spiderforge's write path — benchmarked before production (Production Acceptance Condition 5).
- Trigger failures abort the `raw_pages` insert (same transaction) — acceptable and loud, never silent loss.
- Uploader transactions must stay short and row-scoped so outbox locks never stall the scraper.
- The full scan runs in `backfill` (initial + manual) and daily `reconcile`.
