# ADR-007: Verify-before-COMMITTED — the full integrity chain and two-phase verified flag

- Status: Accepted
- Date: 2026-12-21

## Context

COMMITTED must mean the Azure object is the authoritative durable copy. A 201 response alone proves nothing about content integrity or metadata durability.

## Decision

The transition to COMMITTED requires all four: object exists, content verified, recovery metadata durable, database recorded success. The chain:

1. **Pre-upload verify** (zero Azure cost): stream the gzip bytes from Postgres, decompress incrementally (`zlib.decompressobj`), assert length == `body_size` and sha256 == `content_hash`. Catches wrong-bytes bugs before any upload.
2. **Conditional create** with the **full recovery metadata in the same `upload_blob` call** (atomic — no window where the blob exists without its metadata), including `verified=false`.
3. **Read-back verify**: download the blob, stream-verify hash and length, compute MD5 for transport integrity.
4. **Set `verified=true` metadata** (one extra write) — this is the durability boundary for recovery: a blob with `verified=true` is self-certifying; one with `verified=false` is re-verified by recovery tooling.
5. **DB row → COMMITTED**, then manifest append (derived index — explicitly NOT part of the COMMITTED definition).

Failure handling: HTTP 409 on create means "uploaded, proceed to verify". Verify failure (hash/length mismatch) is a data-integrity violation → QUARANTINED + diagnostic record; the retry uses a new record_id (ADR-004). Ambiguous timeouts resolve through the same 409-verify path.

Read-back doubles Azure egress (~$0.087/GB in West Europe) — accepted as the price of the zero-loss gate; a sampled audit mode may replace full read-back later, but never before the catastrophic suite has proven the recovery path.

## Consequences

- Every COMMITTED object has been read back and verified byte-for-byte.
- Recovery tooling can trust `verified=true` blobs without re-reading them (though it may, cheaply, for audits).
- Empty bodies are valid (gzip of empty bytes, size 0) and covered by tests.
