"""Recovery metadata contract: round trips, and the ADR-013 failure behavior
(absent/malformed/unexpected values are flagged, never dropped or crashing)."""

import hashlib
from datetime import UTC, datetime
from uuid import uuid4

from arachne.contracts.metadata import (
    SCRAPER_VERSION_UNVERIFIED,
    build_blob_metadata,
    parse_blob_metadata,
)


def _metadata(*, verified: bool) -> dict[str, str]:
    return build_blob_metadata(
        record_id=uuid4(),
        raw_pages_id=7,
        revision=0,
        idempotency_key=hashlib.sha256(b"x").hexdigest(),
        source="test-site",
        entity="html",
        source_url="https://example.test/page",
        captured_at=datetime(2026, 12, 21, 10, 0, tzinfo=UTC),
        created_at_db=datetime(2026, 12, 21, 10, 0, 1, tzinfo=UTC),
        payload_sha256=hashlib.sha256(b"body").hexdigest(),
        body_size=4,
        content_type="text/html",
        upload_run_id=uuid4(),
        uploader_version="0.1.0",
        schema_version="1",
        verified=verified,
        blob_size=123,
    )


def test_round_trip() -> None:
    for verified in (False, True):
        raw = _metadata(verified=verified)
        parsed = parse_blob_metadata(raw)
        assert parsed.complete, parsed.issues
        assert parsed.record is not None
        assert parsed.record.verified is verified
        assert parsed.record.scraper_version is None  # unverified sentinel
        assert parsed.record.raw_pages_id == 7
        assert parsed.record.revision == 0
        assert parsed.record.body_size == 4


def test_missing_required_fields_flagged() -> None:
    raw = _metadata(verified=True)
    for key in ("record_id", "payload_sha256", "idempotency_key", "source_url"):
        broken = {k: v for k, v in raw.items() if k != key}
        parsed = parse_blob_metadata(broken)
        assert not parsed.complete
        assert parsed.record is None
        assert any(key in issue for issue in parsed.issues) or any(
            "missing or invalid" in issue for issue in parsed.issues
        )


def test_unknown_version_flagged() -> None:
    raw = _metadata(verified=True)
    raw["metadata_version"] = "99"
    parsed = parse_blob_metadata(raw)
    assert any("metadata_version" in issue for issue in parsed.issues)


def test_malformed_values_flagged() -> None:
    raw = _metadata(verified=True)
    raw["body_size"] = "not-a-number"
    parsed = parse_blob_metadata(raw)
    assert not parsed.complete
    assert any("body_size" in issue for issue in parsed.issues)

    raw = _metadata(verified=True)
    raw["revision"] = "NaN"
    parsed = parse_blob_metadata(raw)
    assert not parsed.complete
    assert any("revision" in issue for issue in parsed.issues)

    raw = _metadata(verified=True)
    raw["verified"] = "maybe"
    parsed = parse_blob_metadata(raw)
    assert any("verified" in issue for issue in parsed.issues)


def test_unexpected_keys_are_issues_not_failures() -> None:
    raw = _metadata(verified=True)
    raw["surprise"] = "field"
    parsed = parse_blob_metadata(raw)
    # ADR-013: unknown keys are reported; the known fields still validate so
    # the blob remains recoverable.
    assert parsed.record is not None
    assert any("unexpected metadata key" in issue for issue in parsed.issues)


def test_scraper_version_unverified_sentinel() -> None:
    raw = _metadata(verified=True)
    assert raw["scraper_version"] == SCRAPER_VERSION_UNVERIFIED
    raw["scraper_version"] = "1.2.0"
    parsed = parse_blob_metadata(raw)
    assert parsed.record is not None
    assert parsed.record.scraper_version == "1.2.0"


def test_metadata_fits_azure_limit() -> None:
    # Azure caps blob metadata at 8 KiB of keys+values.
    size = sum(len(k) + len(v) for k, v in _metadata(verified=True).items())
    assert size < 8 * 1024


def _metadata_with_url(source_url: str, *, verified: bool = False) -> dict[str, str]:
    return build_blob_metadata(
        record_id=uuid4(),
        raw_pages_id=7,
        revision=0,
        idempotency_key=hashlib.sha256(b"x").hexdigest(),
        source="test-site",
        entity="html",
        source_url=source_url,
        captured_at=datetime(2026, 12, 21, 10, 0, tzinfo=UTC),
        created_at_db=datetime(2026, 12, 21, 10, 0, 1, tzinfo=UTC),
        payload_sha256=hashlib.sha256(b"body").hexdigest(),
        body_size=4,
        content_type="text/html",
        upload_run_id=uuid4(),
        uploader_version="0.1.0",
        schema_version="1",
        verified=verified,
        blob_size=123,
    )


def test_non_ascii_source_url_is_percent_encoded() -> None:
    # Issue #13: Azure metadata values are HTTP headers and must be ASCII —
    # a unicode URL would fail create_blob with "characters not permitted".
    url = "https://www.dw.com/de/mada-masr-ägyptens-unabhängiger/a-80279364"
    raw = _metadata_with_url(url)
    for value in raw.values():
        value.encode("ascii")  # every value must be ASCII-safe
    assert raw["source_url_encoding"] == "percent"

    parsed = parse_blob_metadata(raw)
    assert parsed.complete, parsed.issues
    assert parsed.record is not None
    assert parsed.record.source_url == url  # exact round-trip


def test_ascii_source_url_untouched() -> None:
    # Already-encoded URLs carry literal %XX — they must not be double-
    # encoded or decoded; existing blobs stay byte-identical on re-stamp.
    url = "https://x.test/a%20b?q=%C3%A4"
    raw = _metadata_with_url(url)
    assert "source_url_encoding" not in raw
    assert raw["source_url"] == url

    parsed = parse_blob_metadata(raw)
    assert parsed.complete, parsed.issues
    assert parsed.record is not None
    assert parsed.record.source_url == url


def test_legacy_blob_without_marker_parses_raw() -> None:
    # Blobs written before the marker existed: no decoding must happen.
    raw = _metadata_with_url("https://x.test/a%20b")
    parsed = parse_blob_metadata(raw)
    assert parsed.record is not None
    assert parsed.record.source_url == "https://x.test/a%20b"


def test_unknown_encoding_marker_reported() -> None:
    raw = _metadata_with_url("https://x.test/some%20url")
    raw["source_url_encoding"] = "rot13"
    parsed = parse_blob_metadata(raw)
    assert parsed.record is not None
    assert parsed.record.source_url == "https://x.test/some%20url"  # kept raw
    assert any("source_url_encoding" in issue for issue in parsed.issues)


def test_marker_without_source_url_does_not_crash() -> None:
    # ADR-013: malformed metadata is reported, never crash-inducing.
    raw = _metadata_with_url("https://x.test/some%20url")
    raw["source_url_encoding"] = "percent"
    del raw["source_url"]
    parsed = parse_blob_metadata(raw)
    assert not parsed.complete
    assert parsed.record is None
