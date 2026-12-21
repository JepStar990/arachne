"""Active/compacted manifest writer (ADR-005).

Active manifests are append blobs under ``manifests/active/`` — a live,
operationally disposable index. When the uploader session closes (or the
compact-manifests command runs), the active manifest is compacted into an
immutable gzipped block blob under ``manifests/compacted/``, which joins the
lifecycle policy (append blobs cannot tier to cold/archive).

Manifests are DERIVED indexes: lines are appended only after COMMITTED, and
neither the active nor the compacted manifest is ever a recovery source
(recovery is blob metadata, ADR-009).
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID

from arachne.storage.base import StorageClient


class ManifestWriter:
    def __init__(
        self,
        storage: StorageClient,
        container: str,
        upload_run_id: UUID,
        *,
        flush_records: int,
        flush_interval_s: float,
    ) -> None:
        self._storage = storage
        self._container = container
        self._run_id = upload_run_id
        self._flush_records = flush_records
        self._flush_interval_s = flush_interval_s
        self._lines: list[str] = []
        self._last_flush = monotonic()
        self._closed = False

    @property
    def active_path(self) -> str:
        return f"active/run_id={self._run_id}.jsonl"

    def compacted_path(self, *, ingested_at: datetime) -> str:
        date = ingested_at.astimezone(UTC).date().isoformat()
        return f"compacted/ingestion_date={date}/run_id={self._run_id}.jsonl.gz"

    async def add(self, record: dict[str, object]) -> None:
        if self._closed:
            raise RuntimeError("manifest writer closed")
        self._lines.append(json.dumps(record, sort_keys=True, default=str))
        count_due = len(self._lines) >= self._flush_records
        time_due = monotonic() - self._last_flush >= self._flush_interval_s
        if count_due or time_due:
            await self.flush()

    async def flush(self) -> None:
        if not self._lines:
            self._last_flush = monotonic()
            return
        payload = ("\n".join(self._lines) + "\n").encode()
        await self._storage.append_manifest(self._container, self.active_path, payload)
        self._lines.clear()
        self._last_flush = monotonic()

    async def compact(self) -> None:
        """Close the run: flush the tail, then write the immutable compacted
        block blob from the active manifest's flushed content."""
        await self.flush()
        self._closed = True
        chunks: list[bytes] = []
        async for chunk in self._storage.download_blob(self._container, self.active_path):
            chunks.append(chunk)
        await self._storage.write_blob(
            self._container,
            self.compacted_path(ingested_at=datetime.now(UTC)),
            gzip.compress(b"".join(chunks)),
            content_type="application/gzip",
        )
