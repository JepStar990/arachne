# ADR-008: LRS redundancy accepted, regional-disaster limitation explicit

- Status: Accepted
- Date: 2026-12-21

## Context

Redundancy options trade cost against failure domains. The requirement is zero data loss; the budget is deliberately small.

## Decision

**Locally redundant storage (LRS)** in North Europe (ADR-001: West Europe was region-ineligible for this subscription) — three synchronous copies within one datacenter, 11-nines durability.

What this buys: survival of disk, node and rack failures; protection against the local machine's death; independence from the single local disk.

What this does NOT buy: survival of a whole-region disaster. ZRS/GRS were rejected for now because (a) they cost more, (b) the archive tier (a core part of the never-delete cost model, ADR-005) has historically not been available under ZRS/GZRS, and (c) the realistic threat model is the local machine dying, not West Europe vanishing.

## Consequences

- This limitation is stated here, in the cost model, and in the reconstruction runbook — it is an accepted, documented risk, not an oversight.
- If the regional-durability requirement rises, the migration path is a new account with ZRS/GRS and a backfill from the LRS archive (the uploader is resumable by design). Tier support for archive under ZRS is re-checked at that point.
- The operator must never interpret "never delete" as "region-proof". The honest statement: never delete protects against loss by policy and local failure; LRS protects against hardware failure; regional loss is out of scope.
