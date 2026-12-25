# ADR-013: Recovery metadata contract — versioned and schema-validated

- Status: Accepted
- Date: 2026-12-21

## Context

Blob metadata is the recovery backbone (ADR-009): reconstruction must work from it alone, potentially years later, written by uploader versions long gone. An implicit key-value convention would rot: renamed keys, changed encodings, or missing fields would silently break reconstruction exactly when it is needed most.

## Decision

The metadata contract is a first-class, versioned interface:

- Every blob carries `metadata_version=1` alongside its record fields.
- The contract is defined as a JSON Schema in `contracts/metadata.schema.json`, and validated in code on write and on read (recovery tooling validates before trusting).
- Reconstruction tests deliberately include absent, malformed, and unexpected field values. The required behavior: such blobs are **flagged as incomplete metadata and reported, never dropped and never crash-inducing** — they remain recoverable by payload hash and path, and the report tells the operator exactly what is missing.
- Bumping the contract (v2) must be an ADR + schema change + dual-read support in recovery tooling before v1 writers are retired. Blob metadata is limited to 8 KB and is not a searchable index — the contract stays flat key-values; rich querying belongs to manifests and the reconstructed outbox.

## Consequences

- Recovery tooling decodes any historical blob it may meet, or says exactly why it cannot.
- The same schema validates both the blob metadata and the manifest record shape (one contract, two carriers).
- Field names are API: renames require a version bump, not an edit.

## Amendment 2026-12-25 (issue #13)

Azure rejects metadata values containing non-ASCII characters (they are
HTTP headers). `source_url` is the only field that legitimately carries
unicode (feed and sitemap URLs with accented slugs). Within `v1`, an
optional marker key was added instead of a version bump — old parsers
must still read new blobs, and new parsers must still read 470k+ legacy
blobs:

- On write: a non-ASCII `source_url` is percent-encoded (UTF-8,
  `quote(safe="")`) and `source_url_encoding=percent` is set. Pure-ASCII
  URLs are emitted untouched — legacy blobs stay byte-identical on the
  verified re-stamp.
- On read: the marker triggers `unquote` — an exact round-trip. A missing
  marker means a legacy (or ASCII) value: never decoded, since legacy
  URLs legitimately contain literal `%XX`.
- An unknown marker value is reported as an issue and the URL kept raw.

