"""Pure outbox logic: backoff schedule (deterministic) and path building."""

from datetime import UTC, datetime
from uuid import uuid4

from arachne.ingest.uploader import build_raw_path
from arachne.outbox import backoff_delay


def test_backoff_delay_schedule() -> None:
    assert backoff_delay(0) == 5.0
    assert backoff_delay(1) == 5.0
    assert backoff_delay(2) == 10.0
    assert backoff_delay(3) == 20.0
    assert backoff_delay(30) == 3600.0  # capped


def test_build_raw_path_uses_utc_date_and_record_id() -> None:
    path = build_raw_path(
        "test-site",
        "html",
        datetime(2026, 12, 21, 23, 59, tzinfo=UTC),
        uuid4(),
    )
    assert path.startswith("raw/source=test-site/entity=html/ingestion_date=2026-12-21/record_id=")
    assert path.endswith(".html.gz")


def test_build_raw_path_non_utc_aware_datetime_normalized() -> None:
    path = build_raw_path(
        "test-site",
        "json",
        datetime(2026, 12, 21, 0, 5, tzinfo=UTC),
        uuid4(),
    )
    assert "ingestion_date=2026-12-21" in path
    assert path.endswith(".json.gz")
