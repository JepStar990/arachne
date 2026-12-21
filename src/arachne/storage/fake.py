"""In-memory StorageClient for tests, including the catastrophic suite.

Failure injection is the point: ``after_write_timeout`` models the ambiguous
network timeout (upload landed, response lost), ``fail_verify`` models a
poisoned blob, and ``fail_create`` models transient outages.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

from arachne.storage.base import BlobInfo, CreateResult


@dataclass
class _FakeBlob:
    data: bytes
    metadata: dict[str, str]
    content_type: str
    appendable: bool = False
    etag: str = ""


class FakeStorageClient:
    def __init__(self) -> None:
        self._objects: dict[tuple[str, str], _FakeBlob] = {}
        self.created: list[tuple[str, str]] = []
        # Injection points.
        self.after_write_timeout: Callable[[str, str], bool] | None = None
        self.fail_verify: Callable[[str, str], bool] | None = None
        self.fail_create: Callable[[str, str], bool] | None = None
        self.auth_ok: bool = True

    async def check_auth(self) -> None:
        if not self.auth_ok:
            raise RuntimeError("auth failure injected")

    async def create_blob(
        self,
        container: str,
        path: str,
        data: bytes,
        *,
        metadata: dict[str, str],
        content_type: str = "application/gzip",
    ) -> CreateResult:
        key = (container, path)
        if self.fail_create and self.fail_create(container, path):
            raise ConnectionError("transient create failure injected")
        if key in self._objects:
            return CreateResult(created=False)
        self._objects[key] = _FakeBlob(
            data=data,
            metadata=dict(metadata),
            content_type=content_type,
            etag=f"etag-{len(self.created) + 1}",
        )
        self.created.append(key)
        if self.after_write_timeout and self.after_write_timeout(container, path):
            raise TimeoutError("response lost after write (ambiguous timeout injected)")
        return CreateResult(created=True, etag=self._objects[key].etag)

    async def download_blob(self, container: str, path: str) -> AsyncIterator[bytes]:
        blob = self._objects[(container, path)]
        if self.fail_verify and self.fail_verify(container, path):
            yield blob.data[: max(1, len(blob.data) // 2)]  # truncated read-back
            return
        yield blob.data

    async def get_properties(self, container: str, path: str) -> BlobInfo:
        blob = self._objects[(container, path)]
        return BlobInfo(
            name=path, size=len(blob.data), metadata=dict(blob.metadata), etag=blob.etag
        )

    async def set_metadata(self, container: str, path: str, metadata: dict[str, str]) -> None:
        self._objects[(container, path)].metadata = dict(metadata)

    async def write_blob(
        self,
        container: str,
        path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        self._objects[(container, path)] = _FakeBlob(
            data=data, metadata={}, content_type=content_type
        )

    async def append_manifest(self, container: str, path: str, lines: bytes) -> None:
        key = (container, path)
        if key not in self._objects:
            self._objects[key] = _FakeBlob(
                data=b"", metadata={}, content_type="application/x-ndjson", appendable=True
            )
        blob = self._objects[key]
        assert blob.appendable, f"append on non-append blob {path}"
        blob.data += lines

    async def list_blobs(self, container: str, prefix: str) -> AsyncIterator[BlobInfo]:
        for (cont, path), blob in sorted(self._objects.items()):
            if cont == container and path.startswith(prefix):
                yield BlobInfo(name=path, size=len(blob.data), metadata=dict(blob.metadata))
