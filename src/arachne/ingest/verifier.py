"""Streaming integrity verification (ADR-007).

The stored bytes are gzip streams; verification decompresses incrementally
(never materializing the full body) and asserts BOTH length and sha256 against
the values raw_pages records (``body_size`` and ``content_hash``). The md5
covers the compressed bytes as read, for transport-integrity comparison
between the pre-upload stream and the read-back stream.
"""

from __future__ import annotations

import hashlib
import zlib
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass

CHUNK_SIZE = 64 * 1024


@dataclass
class VerifyResult:
    ok: bool
    sha256: str
    size: int
    md5: str

    @property
    def failure(self) -> str | None:
        if self.ok:
            return None
        if self.size != self.expected_size:
            return f"size mismatch: expected {self.expected_size}, got {self.size}"
        return f"sha256 mismatch: expected {self.expected_sha256}, got {self.sha256}"

    expected_sha256: str = ""
    expected_size: int = -1


def verify_gzip_bytes(data: bytes, *, expected_sha256: str, expected_size: int) -> VerifyResult:
    """Verify an in-memory gzip payload (the raw_pages.body read from the DB)."""
    return _verify_chunks(_chunks_of_bytes(data), expected_sha256, expected_size)


async def verify_gzip_stream(
    stream: AsyncIterator[bytes], *, expected_sha256: str, expected_size: int
) -> VerifyResult:
    """Verify a streamed gzip payload (the Azure read-back)."""
    return await _verify_chunks_async(stream, expected_sha256, expected_size)


def _verify_chunks(
    chunks: Iterable[bytes], expected_sha256: str, expected_size: int
) -> VerifyResult:
    decompressor = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    sha = hashlib.sha256()
    md5 = hashlib.md5()
    size = 0
    decompression_error = False
    try:
        for chunk in chunks:
            md5.update(chunk)
            out = decompressor.decompress(chunk)
            sha.update(out)
            size += len(out)
        tail = decompressor.flush()
        sha.update(tail)
        size += len(tail)
    except zlib.error:
        # Corrupt gzip stream: a verification failure, never an exception.
        decompression_error = True
    ok = (
        not decompression_error
        and size == expected_size
        and sha.hexdigest() == expected_sha256
    )
    return VerifyResult(
        ok=ok,
        sha256=sha.hexdigest(),
        size=size,
        md5=md5.hexdigest(),
        expected_sha256=expected_sha256,
        expected_size=expected_size,
    )


async def _verify_chunks_async(
    chunks: AsyncIterator[bytes], expected_sha256: str, expected_size: int
) -> VerifyResult:
    decompressor = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    sha = hashlib.sha256()
    md5 = hashlib.md5()
    size = 0
    decompression_error = False
    try:
        async for chunk in chunks:
            md5.update(chunk)
            out = decompressor.decompress(chunk)
            sha.update(out)
            size += len(out)
        tail = decompressor.flush()
        sha.update(tail)
        size += len(tail)
    except zlib.error:
        decompression_error = True
    ok = (
        not decompression_error
        and size == expected_size
        and sha.hexdigest() == expected_sha256
    )
    return VerifyResult(
        ok=ok,
        sha256=sha.hexdigest(),
        size=size,
        md5=md5.hexdigest(),
        expected_sha256=expected_sha256,
        expected_size=expected_size,
    )


def _chunks_of_bytes(data: bytes) -> Iterable[bytes]:
    for offset in range(0, len(data), CHUNK_SIZE):
        yield data[offset : offset + CHUNK_SIZE]
