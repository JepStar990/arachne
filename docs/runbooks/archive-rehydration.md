# Runbook: Archive rehydration (ADR-005)

> **Dormant since 2027-01-01** — tier-down was removed (ADR-005 amendment):
> all blobs stay Hot. Keep this runbook for the day tiering is reintroduced
> by a future ADR.

Archive-tier blobs are not readable until rehydrated — this is a real
recovery dependency, not an afterthought.

## Facts

| Item | Value |
|---|---|
| Rehydration to hot | Hours (typically ≤ 15 h; priority rehydration can be faster and costs more) |
| Cost | Rehydrate data-read per GB (~$0.022/GB) + early-delete if the tier is reversed within the tier minimum |
| Minimum archive stay | 180 days by policy (lifecycle); manual early moves pay penalties |
| What does NOT need rehydration | **Metadata listing** — `list_blobs(include=metadata)` works on archive blobs. Catalogue reconstruction and reconciliation never read payloads, so they never rehydrate |

## Recovery while the local server is down

1. **Catalogue**: `arachne rebuild` enumerates metadata only — no
   rehydration, no local server needed beyond the replacement machine.
2. **Payloads**: content reads (verify, restore, re-extract) require
   rehydration first. Scope it narrowly: rehydrate only the prefix/record
   set you actually need, not the whole archive.

## Rehydrating a targeted set

Per blob (portal or CLI): set tier `Hot`/`Cool` with standard priority, wait
for the rehydrate operation to complete, then read.

Lifecycle caution: our lifecycle policy re-archives at 180 days of age — a
rehydrated blob that sits longer than the tier-minimum will be moved back by
policy; that is expected and harmless.

## The drill (Phase 6, then annually)

1. Pick 3 committed records older than 180 days.
2. Rehydrate them, measure the elapsed time and cost, record both.
3. Read back each blob and verify sha256 against the outbox row.
4. Confirm catalogue reconciliation still passes with those blobs archived
   again (metadata-only, no rehydration).

The archive tier is not "operationally safe" until this drill has passed once
against real Azure — the acceptance condition from the approved plan.
