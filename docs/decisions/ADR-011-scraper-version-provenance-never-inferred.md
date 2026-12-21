# ADR-011: Capture provenance is never inferred from uploader time

- Status: Accepted
- Date: 2026-12-21

## Context

Provenance ("which scraper version produced this capture") matters for auditability. The uploader runs on the same box as a spiderforge checkout, so reading its git HEAD at claim time is tempting — but a capture made under version 1.2.0 that is claimed after a 1.3.0 deploy would be mislabeled. Inferred provenance is worse than no provenance: it looks confirmed while being wrong.

## Decision

- `outbox.scraper_version` is **null unless spiderforge itself emits it** (a future, optional spiderforge change — out of scope now).
- The manifest/metadata field is recorded as `"unverified"` when null, so downstream consumers can never mistake absence for confirmation.
- `uploader_version` (arachne's own version) is always recorded separately — the processing software's version, which IS knowable.
- Historical rows (`run_id`) are never manufactured: `run_id` stays null for rows the trigger created, and `upload_run_id` (the uploader session UUID) is kept distinct so upload grouping never masquerades as scrape provenance.

## Consequences

- Audit queries can distinguish "provenance confirmed by the scraper" from "unverified" and from "processed by arachne X under session Y".
- Adding capture-time emission to spiderforge (both `scraper_version` and `run_id`) is the clean future path and needs no arachne schema change.
- Any future code that reads spiderforge's git HEAD for ANY purpose must be reviewed against this ADR.
