# ADR-014: Raw retention env contract — outbox-aware mode only

- Status: Accepted
- Date: 2026-12-24

## Context

The uploader's startup guard has refused to run whenever
`SPIDERFORGE_RAW_RETENTION_DAYS` is non-zero, because spiderforge's
retention deleted raw pages blindly by `fetched_at` — a page the uploader
had not archived yet would be destroyed. Retention therefore stayed
disabled while the local `raw_pages` table grew to ~29 GB, even though
every page is now archived in Azure (381k COMMITTED, reconcile clean).

Spiderforge issue #93 makes retention outbox-aware: it deletes a page
only when an `ingestion_outbox` row with status `COMMITTED` exists for it
(uploaded + read-back verified, and never re-armed after commit), paced in
batches, and warn-and-skips when the outbox is missing.

## Decision

1. **The guard becomes mode-aware, not removed.** Arachne cannot inspect
   spiderforge's code version, so the env pair is the contract:
   `SPIDERFORGE_RAW_RETENTION_DAYS>0` is accepted only when
   `SPIDERFORGE_RAW_RETENTION_MODE=outbox_aware` is set in the same
   process env. Days>0 without the mode (or with an unknown mode) still
   refuses to start — an operator pointing old spiderforge code at
   retention stays protected by the crash loop.
2. **Both units carry the pair.** The spiderforge-scheduler unit (which
   deletes) and the arachne-uploader unit (whose guard reads its own
   process env) set the same two `Environment=` lines. The worker unit
   needs nothing: it runs no scheduler on this box
   (`SPIDERFORGE_SCHEDULER_ENABLED=false`).
3. **The guard's stale ADR-003 citation is dropped.** ADR-003 covers the
   trigger + anti-join, not the guard; this ADR records the contract.

## Consequences

- Retention can run while the uploader is live, with the deletable
  predicate mirrored from the enqueue guards (any-COMMITTED implies no
  future re-arm), so the archive remains the authoritative copy.
- Any node running spiderforge must run the outbox-aware retention code
  before its unit may set the days env var; the guard enforces this
  ordering by construction.
- FAILED/QUARANTINED/active rows keep their raw page forever — operator
  intervention (re-arm, manual upload) remains possible.
