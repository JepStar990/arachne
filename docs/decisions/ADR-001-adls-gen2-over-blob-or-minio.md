# ADR-001: ADLS Gen2 over plain Blob Storage or local MinIO

- Status: Accepted
- Date: 2026-12-21

## Context

The raw archive needs durable storage for ~20 GB today (277k gzip-compressed raw pages), growing by tens of GB per year. The local machine has a single 98 GB disk (59 GB free), has hard power-died repeatedly, and has no offsite copy. Candidates: plain Azure Blob Storage, ADLS Gen2 (Blob Storage with hierarchical namespace enabled), or a local MinIO deployment.

## Decision

Use **Azure Data Lake Storage Gen2** (hierarchical namespace enabled) in **North Europe**, LRS, as the sole archive tier. (West Europe was the original choice but is not accepting new storage customers on this subscription — region eligibility was the deciding constraint, not cost.)

Why Gen2 over plain Blob: hierarchical namespace gives filesystem semantics and directory-level access control, which future analytics consumers (Spark/Fabric/Databricks) require, and it **cannot be enabled later** — the decision is irreversible, so it must be made now. The cost is identical to plain Blob Storage for our access pattern (object PUT/GET via the Blob API, which works on HNS accounts).

Why not local MinIO: the 59 GB free disk caps the archive at roughly half of one takealot-scale crawl (~110 GB estimated); a single consumer disk with no replication cannot support "no data loss tolerated"; and adding redundancy locally would require hardware the operator does not have. The ~$0.02/GB/month archive cost is the cheapest way to buy 3-copy, 11-nines durability.

## Consequences

- The hierarchical namespace is a one-way door — accepted deliberately.
- Blob versioning is not available on HNS accounts (ADR-004 designs around this with create-only writes and immutable paths).
- All code must use the Blob API (`azure-storage-blob`); the Data Lake SDK is out of scope for this project.
- LRS means single-region durability — the regional-disaster trade-off is documented in ADR-008.
