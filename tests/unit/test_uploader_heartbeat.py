"""Heartbeat cadence (ADR-009): written on idle cycles too, and a failed
heartbeat must never kill the uploader loop (issue #6)."""

from __future__ import annotations

from time import monotonic

from arachne.config.settings import Settings
from arachne.ingest.uploader import _heartbeat_if_due
from arachne.storage.fake import FakeStorageClient


async def test_heartbeat_respects_cadence(
    fake_storage: FakeStorageClient, settings: Settings
) -> None:
    writes = 0
    original = fake_storage.write_blob

    async def counting(
        container: str, path: str, data: bytes, *, content_type: str
    ) -> None:
        nonlocal writes
        writes += 1
        await original(container, path, data, content_type=content_type)

    fake_storage.write_blob = counting

    # Anchor on the current monotonic clock: on a freshly booted runner it
    # is near zero, so a zero epoch would still be inside the first interval.
    epoch = monotonic() - settings.heartbeat_interval_s - 1
    last = await _heartbeat_if_due(fake_storage, settings, "worker-a", epoch)
    assert writes == 1

    # Within the interval: no second write.
    last = await _heartbeat_if_due(fake_storage, settings, "worker-a", last)
    assert writes == 1

    # After the interval elapses: writes again (same path, overwritten).
    last = await _heartbeat_if_due(
        fake_storage, settings, "worker-a", last - settings.heartbeat_interval_s - 1
    )
    assert writes == 2

    blobs = [info async for info in fake_storage.list_blobs("control", "heartbeat/")]
    assert len(blobs) == 1  # one heartbeat path, overwritten in place


async def test_heartbeat_failure_does_not_raise(
    fake_storage: FakeStorageClient, settings: Settings
) -> None:
    async def boom(
        container: str, path: str, data: bytes, *, content_type: str
    ) -> None:
        raise ConnectionError("injected outage")

    fake_storage.write_blob = boom

    # Must not raise, and must advance the clock so the next cycle retries.
    epoch = monotonic() - settings.heartbeat_interval_s - 1
    last = await _heartbeat_if_due(fake_storage, settings, "worker-b", epoch)
    assert last > epoch
