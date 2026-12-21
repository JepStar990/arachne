"""The storage seam the uploader codes against."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class CreateResult:
    """Outcome of a conditional create.

    ``created=False`` means the object already existed (HTTP 409) — the caller
    proceeds to verify the EXISTING object (ADR-007), never overwrites.
    """

    created: bool
    etag: str | None = None


@dataclass
class BlobInfo:
    name: str
    size: int
    metadata: dict[str, str] = field(default_factory=dict)
    tier: str | None = None
    etag: str | None = None


class StorageClient(Protocol):
    async def check_auth(self) -> None:
        """Acquire credentials and ping storage; raise on auth/config failure."""
        ...

    async def create_blob(
        self,
        container: str,
        path: str,
        data: bytes,
        *,
        metadata: dict[str, str],
        content_type: str = "application/gzip",
    ) -> CreateResult:
        """Conditional create (If-None-Match: *). Never overwrites."""
        ...

    def download_blob(self, container: str, path: str) -> AsyncIterator[bytes]:
        """Stream the object's bytes (chunked)."""
        ...

    async def get_properties(self, container: str, path: str) -> BlobInfo:
        """Size, tier and metadata of an existing object."""
        ...

    async def set_metadata(self, container: str, path: str, metadata: dict[str, str]) -> None:
        """Replace the object's metadata (verified flag flip, ADR-007)."""
        ...

    async def write_blob(
        self,
        container: str,
        path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        """Plain create/overwrite for manifests, diagnostics and control files."""
        ...

    async def append_manifest(self, container: str, path: str, lines: bytes) -> None:
        """Append bytes to an append blob (active manifests, ADR-005)."""
        ...

    def list_blobs(self, container: str, prefix: str) -> AsyncIterator[BlobInfo]:
        """List objects under a prefix WITH metadata (reconstruction)."""
        ...
