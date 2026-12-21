# ADR-002: Hybrid architecture — local ingestion, Azure durability, no Azure compute

- Status: Accepted
- Date: 2026-12-21

## Context

The scraper runs on a local server and the operator prefers ingestion to stay there. A fully Azure pipeline (Functions, Event Grid, Service Bus) was considered, as was a fully local one.

## Decision

**Hybrid:** the ingestion pipeline (outbox, uploader, reconciliation, backups) runs on the local server; Azure hosts only the storage account. No Azure compute of any kind initially.

Why:
- Azure ingress is free, so uploading from the local server to Azure is the natural, cheapest direction.
- Postgres on the local box is already the source of truth for every raw page; the outbox table lives beside it with zero extra infrastructure.
- Functions/Event Grid/Service Bus would cost money to solve an orchestration problem that does not exist yet — a single uploader process with `FOR UPDATE SKIP LOCKED` claims is sufficient. If a downstream event-driven consumer appears later, Azure Queue Storage can be added then (ADR deliberately defers it).

## Consequences

- The uploader's availability depends on the local box — mitigated by the external heartbeat (control/heartbeat) monitored from GitHub Actions.
- No Key Vault: the cert-based identity (ADR-006) holds no secrets worth vaulting.
- The disaster-recovery story must survive the local box's death entirely through Azure (the catastrophic failure test, see ADR-009).
