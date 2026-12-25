"""The recovery metadata contract (ADR-013).

Every raw blob carries these fields as Azure blob metadata, written atomically
with the upload. Reconstruction from a blob listing must rebuild the ingestion
catalogue from these fields alone — so the contract is versioned
(``metadata_version``) and strictly validated on both write and read.

Two carriers share this shape: the blob metadata dictionary (all values are
strings) and the manifest record (JSON, ADR-005). Blob metadata is capped at
8 KiB by Azure; this contract is deliberately flat key-value pairs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote, unquote
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

METADATA_VERSION = "1"
SCRAPER_VERSION_UNVERIFIED = "unverified"

#: Value of ``source_url_encoding``: the URL was percent-encoded (UTF-8)
#: because Azure blob metadata values are HTTP headers and must be ASCII.
URL_PERCENT_ENCODING = "percent"

#: Entity values (ADR-004 path scheme; mapping defined in arachne.ingest.entity).
ENTITIES = ("html", "json", "feed", "xml", "other")

_KNOWN_KEYS = {
    "metadata_version",
    "record_id",
    "raw_pages_id",
    "revision",
    "idempotency_key",
    "upload_run_id",
    "source",
    "entity",
    "source_url",
    "source_url_encoding",
    "captured_at",
    "created_at_db",
    "payload_sha256",
    "body_size",
    "blob_size",
    "content_type",
    "compression",
    "scraper_version",
    "uploader_version",
    "schema_version",
    "verified",
}


class RecoveryMetadata(BaseModel):
    """The full recovery record for one archived raw object."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    metadata_version: str = Field(default=METADATA_VERSION)
    record_id: UUID
    raw_pages_id: int
    revision: int = Field(ge=0)
    idempotency_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    upload_run_id: UUID | None = None
    source: str = Field(min_length=1, max_length=64)
    entity: str = Field(pattern=r"^(html|json|feed|xml|other)$")
    source_url: str = Field(min_length=1, max_length=2048)
    captured_at: datetime
    created_at_db: datetime | None = None
    payload_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    body_size: int = Field(ge=0)
    blob_size: int | None = Field(default=None, ge=0)
    content_type: str | None = Field(default=None, max_length=128)
    compression: str = "gzip"
    scraper_version: str | None = None
    uploader_version: str | None = None
    schema_version: str | None = None
    verified: bool

    def to_blob_metadata(self, *, blob_size: int) -> dict[str, str]:
        """Render as Azure blob metadata (all-string values, 8 KiB-safe).

        Azure metadata values are HTTP headers and must be ASCII (issue
        #13): a non-ASCII ``source_url`` is percent-encoded (UTF-8) and the
        marker ``source_url_encoding=percent`` set, so the parse side can
        decode it back exactly. Pure-ASCII URLs are emitted untouched —
        existing blobs stay byte-identical on the verified re-stamp.
        """
        source_url = self.source_url
        source_url_encoding: str | None = None
        if not source_url.isascii():
            source_url = quote(source_url, safe="")
            source_url_encoding = URL_PERCENT_ENCODING
        values: dict[str, str | None] = {
            "metadata_version": self.metadata_version,
            "record_id": str(self.record_id),
            "raw_pages_id": str(self.raw_pages_id),
            "revision": str(self.revision),
            "idempotency_key": self.idempotency_key,
            "upload_run_id": str(self.upload_run_id) if self.upload_run_id else None,
            "source": self.source,
            "entity": self.entity,
            "source_url": source_url,
            "source_url_encoding": source_url_encoding,
            "captured_at": _iso(self.captured_at),
            "created_at_db": _iso(self.created_at_db),
            "payload_sha256": self.payload_sha256,
            "body_size": str(self.body_size),
            "blob_size": str(blob_size),
            "content_type": self.content_type,
            "compression": self.compression,
            "scraper_version": self.scraper_version or SCRAPER_VERSION_UNVERIFIED,
            "uploader_version": self.uploader_version,
            "schema_version": self.schema_version,
            "verified": "true" if self.verified else "false",
        }
        # Azure rejects empty-string metadata values; omit them entirely.
        return {k: v for k, v in values.items() if v is not None and v != ""}


@dataclass
class MetadataParseResult:
    """Outcome of parsing blob metadata read back from Azure.

    ``complete`` means every required field parsed and validated. A blob whose
    metadata is incomplete is NEVER dropped: it is reported with its issues and
    stays recoverable by payload hash and path (ADR-013).
    """

    record: RecoveryMetadata | None
    issues: list[str]

    @property
    def complete(self) -> bool:
        return self.record is not None and not self.issues


def parse_blob_metadata(raw: dict[str, str]) -> MetadataParseResult:
    """Parse and validate a blob metadata dictionary from Azure.

    Unexpected keys and malformed values are issues, not failures: recovery
    tooling reports them and continues with what is provable.
    """
    issues: list[str] = []
    if "metadata_version" in raw and raw["metadata_version"] != METADATA_VERSION:
        issues.append(f"unknown metadata_version={raw['metadata_version']!r}")

    coerced: dict[str, str] = {}
    for key, value in raw.items():
        if key not in _KNOWN_KEYS:
            # ADR-013: unexpected keys are reported, not fatal — the known
            # fields must still validate so the blob stays recoverable.
            issues.append(f"unexpected metadata key: {key}")
            continue
        if key == "raw_pages_id" and not value.isdigit():
            issues.append(f"raw_pages_id not an integer: {value!r}")
            continue
        if key == "revision" and not value.isdigit():
            issues.append(f"revision not an integer: {value!r}")
            continue
        if key == "body_size" and not value.isdigit():
            issues.append(f"body_size not an integer: {value!r}")
            continue
        if key == "blob_size" and not value.isdigit():
            issues.append(f"blob_size not an integer: {value!r}")
            continue
        if key == "verified" and value not in ("true", "false"):
            issues.append(f"verified not true|false: {value!r}")
            continue
        if key == "idempotency_key" and len(value) != 64:
            issues.append(f"idempotency_key wrong length: {len(value)}")
        if key == "payload_sha256" and len(value) != 64:
            issues.append(f"payload_sha256 wrong length: {len(value)}")
        if key == "source_url_encoding" and value != URL_PERCENT_ENCODING:
            issues.append(f"unknown source_url_encoding: {value!r}")
        coerced[key] = value

    if (
        coerced.get("source_url_encoding") == URL_PERCENT_ENCODING
        and "source_url" in coerced
    ):
        # Issue #13: encoded on write because Azure metadata must be ASCII;
        # unquote returns the exact original URL (quote/unquote round-trip).
        coerced["source_url"] = unquote(coerced["source_url"])
    coerced.pop("source_url_encoding", None)

    record: RecoveryMetadata | None = None
    try:
        record = RecoveryMetadata.model_validate(
            {
                **coerced,
                "raw_pages_id": int(coerced["raw_pages_id"]),
                "revision": int(coerced["revision"]),
                "body_size": int(coerced["body_size"]),
                "blob_size": int(coerced["blob_size"]) if "blob_size" in coerced else None,
                "verified": coerced["verified"] == "true",
                "record_id": UUID(coerced["record_id"]),
                "upload_run_id": (
                    UUID(coerced["upload_run_id"]) if "upload_run_id" in coerced else None
                ),
                "captured_at": datetime.fromisoformat(coerced["captured_at"]),
                "created_at_db": (
                    datetime.fromisoformat(coerced["created_at_db"])
                    if coerced.get("created_at_db")
                    else None
                ),
                "scraper_version": (
                    None
                    if coerced.get("scraper_version") == SCRAPER_VERSION_UNVERIFIED
                    else coerced.get("scraper_version")
                ),
            }
        )
    except (ValidationError, KeyError, ValueError) as exc:
        missing = [e["loc"][0] for e in exc.errors()] if isinstance(exc, ValidationError) else []
        issues.append(f"required fields missing or invalid: {sorted(set(missing))}")
    return MetadataParseResult(record=record, issues=issues)


def build_blob_metadata(
    *,
    record_id: UUID,
    raw_pages_id: int,
    revision: int,
    idempotency_key: str,
    source: str,
    entity: str,
    source_url: str,
    captured_at: datetime,
    created_at_db: datetime | None,
    payload_sha256: str,
    body_size: int,
    content_type: str | None,
    upload_run_id: UUID | None,
    uploader_version: str | None,
    schema_version: str | None,
    verified: bool,
    blob_size: int,
) -> dict[str, str]:
    """Build the metadata dictionary written with the upload (verified=false)."""
    if entity not in ENTITIES:
        raise ValueError(f"invalid entity {entity!r}")
    return RecoveryMetadata(
        record_id=record_id,
        raw_pages_id=raw_pages_id,
        revision=revision,
        idempotency_key=idempotency_key,
        upload_run_id=upload_run_id,
        source=source,
        entity=entity,
        source_url=source_url,
        captured_at=captured_at,
        created_at_db=created_at_db,
        payload_sha256=payload_sha256,
        body_size=body_size,
        content_type=content_type,
        uploader_version=uploader_version,
        schema_version=schema_version,
        verified=verified,
    ).to_blob_metadata(blob_size=blob_size)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()
