"""The ingestion pipeline: verification, entity mapping, uploader loop."""

from arachne.ingest.entity import entity_from_content_type
from arachne.ingest.verifier import VerifyResult, verify_gzip_bytes, verify_gzip_stream

__all__ = [
    "VerifyResult",
    "entity_from_content_type",
    "verify_gzip_bytes",
    "verify_gzip_stream",
]
