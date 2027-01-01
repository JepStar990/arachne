# ADR-005: Never-delete lifecycle with two documented exceptions

- Status: Accepted
- Date: 2026-12-21

## Context

"No data loss will be tolerated" means historical raw data must remain recoverable forever. Lifecycle rules are the zero-compute way to keep that affordable.

## Decision

Lifecycle policy on the data account:

- `raw/`, `quarantine/`, `manifests/compacted/`: hot → cool at 30 days → cold at 90 days → archive at 180 days. **No deletion, ever.**
- `manifests/active/`: excluded from tiering — active manifests are append blobs, and Azure lifecycle rules cannot tier append blobs beyond hot/cool (see below).
- `control/backups/`: delete after 35 days — these dumps are regenerated nightly, so old copies are superseded, not lost. The payloads they protect remain under the never-delete rule.

Why the active/compacted manifest split: append blobs are crash-safe for a live JSONL index but cannot tier to cold/archive. When a run closes, its active manifest is **compacted into an immutable block blob** (`manifests/compacted/ingestion_date=<d>/run_id=<r>.jsonl.gz`), which joins the tiering policy like any raw object. Active manifests stay small (one per uploader session) and are operationally disposable.

Why delete-after-35d for backups and not "keep newest N": Azure lifecycle rules have no keep-newest-N action, and uploader-side rotation code is a second failure mode. A 35-day rolling window of nightly dumps gives point-in-time recovery over a month with zero code. The 35-day window is an initial operating assumption tied to defined RPO/RTO (ADR-009) and is revisited on evidence.

## Consequences

- Archive-tier objects need rehydration before reads — a real recovery dependency with its own runbook (docs/runbooks/archive-rehydration.md).
- Early-delete penalties do not apply: objects only leave tiers via lifecycle progression, never early.
- Locking (`CanNotDelete`) and the no-delete data-plane role (ADR-006) back the policy; the policy itself is the budget instrument.

## Amendment 2027-01-01 (cost review)

The tier-down chain (hot → cool 30d → cold 90d → archive 180d) is **superseded**: `raw/`, `quarantine/`, and `manifests/compacted/` stay **Hot indefinitely**.

Evidence: the December 2026 bill was 82% Hot write operations (the creates) with capacity at $0.27 for ~20GB. Each tier transition bills as a write operation at the destination tier's rate, and cooler tiers have higher per-op rates (North Europe per 10k writes: hot $0.065, cool $0.10, cold $0.18, archive $0.11). On the ~1.06M existing blobs the chain would have cost ~$41 of transition ops over six months — several times the upload cost — to save ~$0.4/month of capacity. Payback per GB was ~4–5 years; at this corpus size the policy was a net loss.

Reversible by a future ADR: revisit when capacity cost becomes material (rough heuristic: >200GB corpus, or a cost review shows otherwise). The `control/backups/` delete-after-35d rule and the never-delete guarantee are unchanged.

Consequences: `docs/runbooks/archive-rehydration.md` is dormant while no objects are tiered. The lifecycle module now holds only the backups rotation rule.
