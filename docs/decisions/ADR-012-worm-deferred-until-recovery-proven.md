# ADR-012: WORM/immutable storage policy evaluated and deferred

- Status: Accepted
- Date: 2026-12-21

## Context

Never-delete lifecycle rules, a `CanNotDelete` lock, and a no-delete data-plane role all prevent deletion through their respective planes — but a privileged principal with write access to policy configuration could still disable them. Azure immutable storage (WORM, time-based retention) is the stronger guarantee: it makes blobs undeletable and unmodifiable even for the account owner until the retention window expires.

## Decision

**Evaluate WORM now, enable later.** The current posture is: no-delete role (ADR-006) + `CanNotDelete` lock + `prevent_destroy` + soft-delete as safety net. WORM time-based retention on the raw container is deferred until the catastrophic failure test (Phase 3) and the real-Azure backfill (Phase 6) have proven the recovery procedures.

Why not now: WORM conflicts with every remediation path until those paths are exercised — poisoned-blob handling (ADR-004's new-record_id retry), quarantine diagnostics, and container lifecycle operations all assume the ability to modify non-raw state. Locking the container before the recovery runbooks are proven would trade a hypothetical threat for a concrete operational trap. The no-delete role already removes the practical deletion path for the only credential that talks to the data plane.

## Consequences

- Re-evaluated after Phase 6, with the retention-window choice (e.g., year-scoped rolling protection) made against measured operational cost.
- Until then, deletion protection relies on policy + lock + least privilege — documented as the accepted residual risk.
