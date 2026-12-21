"""Streaming verification: correctness and the empty-body edge (ADR-007)."""

import gzip
import hashlib

from arachne.ingest.verifier import verify_gzip_bytes


def _gz(body: bytes) -> bytes:
    return gzip.compress(body)


def test_ok() -> None:
    body = b"<html><body>hello</body></html>"
    result = verify_gzip_bytes(
        _gz(body), expected_sha256=hashlib.sha256(body).hexdigest(), expected_size=len(body)
    )
    assert result.ok
    assert result.size == len(body)
    assert result.sha256 == hashlib.sha256(body).hexdigest()


def test_empty_body_is_valid() -> None:
    # gzip of empty bytes is a valid 20-byte stream; body_size 0 (ADR-007).
    body = b""
    result = verify_gzip_bytes(
        _gz(body), expected_sha256=hashlib.sha256(body).hexdigest(), expected_size=0
    )
    assert result.ok
    assert result.size == 0


def test_size_mismatch() -> None:
    body = b"hello world"
    result = verify_gzip_bytes(
        _gz(body), expected_sha256=hashlib.sha256(body).hexdigest(), expected_size=len(body) + 5
    )
    assert not result.ok
    assert "size mismatch" in (result.failure or "")


def test_hash_mismatch() -> None:
    body = b"hello world"
    result = verify_gzip_bytes(
        _gz(body), expected_sha256="0" * 64, expected_size=len(body)
    )
    assert not result.ok
    assert "sha256 mismatch" in (result.failure or "")


def test_truncated_gzip_fails() -> None:
    body = b"hello world" * 100
    truncated = _gz(body)[:-10]
    result = verify_gzip_bytes(
        truncated, expected_sha256=hashlib.sha256(body).hexdigest(), expected_size=len(body)
    )
    assert not result.ok


def test_md5_covers_compressed_bytes() -> None:
    body = b"same content, different container bytes"
    gz_a = _gz(body)
    result_a = verify_gzip_bytes(
        gz_a, expected_sha256=hashlib.sha256(body).hexdigest(), expected_size=len(body)
    )
    result_b = verify_gzip_bytes(
        gz_a, expected_sha256=hashlib.sha256(body).hexdigest(), expected_size=len(body)
    )
    assert result_a.md5 == result_b.md5 == hashlib.md5(gz_a).hexdigest()
