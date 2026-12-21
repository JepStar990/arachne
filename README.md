# arachne

The cloud-native raw data landing zone for [spiderforge](https://github.com/JepStar990/spiderforge) — durable storage, provenance, replayability, schema evolution, observability, security and controlled cost.

Spiderforge crawls and stores raw pages in its operational PostgreSQL database. Arachne offloads those pages, byte-for-byte, into Azure Data Lake Storage Gen2 as the durable, never-deleted archive — while ingestion itself stays on the local server (hybrid architecture, zero Azure compute).

**Status:** Phase 1 — architecture, ADRs, CI skeleton. No Azure resources have been provisioned yet; provisioning is gated behind an explicit cost review and approval (Phase 5).

## Architecture

```mermaid
flowchart LR
    subgraph local["Local server"]
        SF["spiderforge<br/>scraper (unchanged)"]
        PG[("PostgreSQL<br/>raw_pages")]
        OB[("ingestion_outbox")]
        UP["arachne-uploader<br/>systemd service"]
        SF -->|"raw_pages INSERT"| PG
        PG -->|"AFTER INSERT trigger<br/>(DDL-only, no scraper change)"| OB
        OB -->|"claim<br/>FOR UPDATE SKIP LOCKED + lease"| UP
        TI["arachne-checkauth.timer<br/>arachne-reconcile.timer<br/>arachne-backup-db.timer"]
        UP -.-> TI
    end
    UP -->|"create-only upload<br/>read-back SHA-256 verify"| ADLS
    GH["GitHub Actions<br/>OIDC federation"] -->|"Terraform only"| ADLS
    subgraph ADLS["ADLS Gen2 — West Europe, LRS, HNS, never-delete"]
        RAW["raw/<br/>payload blobs + recovery metadata"]
        MAN["manifests/<br/>active append blobs + compacted block blobs"]
        CON["control/<br/>checkpoints, pg_dump, heartbeat"]
        QUA["quarantine/<br/>diagnostic records"]
    end
```

## The upload chain

```mermaid
sequenceDiagram
    participant PG as PostgreSQL
    participant TR as ingestion_outbox trigger
    participant UP as arachne-uploader
    participant AZ as ADLS Gen2

    PG->>TR: raw_pages row committed
    TR->>TR: insert PENDING outbox row (same transaction)
    UP->>PG: claim batch (FOR UPDATE SKIP LOCKED, lease)
    UP->>UP: stream gunzip, pre-verify sha256 + length
    UP->>AZ: create-only upload (If-None-Match: *) + full metadata
    AZ-->>UP: 201 (or 409 -> verify existing)
    UP->>AZ: read-back, verify hash + length
    UP->>AZ: set metadata verified=true
    UP->>PG: status COMMITTED (object + verify + metadata + DB record)
    UP->>AZ: append manifest line (derived index, after COMMITTED)
```

## Outbox state machine

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> PROCESSING: claim (SKIP LOCKED + lease)
    PROCESSING --> UPLOADED: 201 created
    UPLOADED --> VERIFIED: read-back hash + length match
    VERIFIED --> COMMITTED: verified=true metadata + DB record
    PROCESSING --> RETRYING: recoverable failure
    RETRYING --> PROCESSING: next_attempt_at reached
    PROCESSING --> FAILED: attempts exhausted
    RETRYING --> FAILED: attempts exhausted
    VERIFIED --> QUARANTINED: integrity violation
    RETRYING --> QUARANTINED: poisoned blob diagnosed
    note right of COMMITTED
        object exists AND content verified AND
        recovery metadata durable AND DB recorded
        success. Manifest append is NOT part of
        the definition (manifests are derived).
    end note
```

## Storage lifecycle (never delete)

```mermaid
flowchart LR
    H["Hot<br/>0-30 days"] -->|lifecycle rule| C["Cool<br/>30-90 days"]
    C -->|lifecycle rule| D["Cold<br/>90-180 days"]
    D -->|lifecycle rule| A["Archive<br/>180+ days"]
    A --> F["Retained forever"]
    F -.->|exception| B["control/backups: delete after 35 days<br/>(regenerated nightly)"]
```

Object paths: `raw/source=<slug>/entity=<e>/ingestion_date=<UTC date>/record_id=<uuid>.<ext>.gz` — record_id is the outbox row id; paths are immutable and create-only.

## Separation of durability from indexing

| Component | Authority | Recoverability |
|---|---|---|
| ADLS raw objects | Authoritative payload archive | Independent of local server |
| Blob recovery metadata | Full provenance + reconstruction record | Independent of PostgreSQL |
| PostgreSQL outbox | Operational ingestion state | Reconstructable from blobs |
| AppendBlob manifests (active) | Operational index | Regeneratable |
| Compacted manifests | Historical ingestion index | Recoverable from raw objects |
| PostgreSQL backup | Operational database recovery | Independent backup |

**The disaster-recovery test that defines success:** the local disk dies permanently immediately after a successful upload. A replacement machine must authenticate to Azure without the original server's credentials, enumerate all committed raw objects, recover their original provenance, reconstruct a PostgreSQL ingestion catalogue, verify payload integrity against SHA-256, identify incomplete metadata, and resume ingestion without duplicates. Acceptance: zero unrecoverable records.

## Repository layout

```
src/arachne/             # the package (CLI: arachne)
contracts/               # manifest + recovery-metadata JSON Schemas
tests/                   # unit / integration (Postgres + Azurite) / catastrophic
infrastructure/terraform # bootstrap, prod environment, storage/identity/lifecycle modules
docs/decisions/          # ADR-001..ADR-013
docs/runbooks/           # bootstrap, cert rotation, reconstruction, reconciliation, rehydration
.github/workflows/       # ci, integration, terraform-plan, terraform-apply, heartbeat-check
```

## Decisions

Every significant choice is recorded as an Architecture Decision Record in [docs/decisions/](docs/decisions/) — from why ADLS Gen2 over MinIO (ADR-001) to why captured provenance is never inferred from uploader time (ADR-011). The full production plan, acceptance conditions and cost model live in the approved plan document alongside this repository's history.

## Quickstart (developer)

```bash
uv sync
uv run pytest tests/unit
uv run arachne version
```

Phase 2 adds the outbox migration, the uploader and the Postgres + Azurite integration suite. Azure provisioning is out of scope until the Phase 5 cost-and-approval gate.
