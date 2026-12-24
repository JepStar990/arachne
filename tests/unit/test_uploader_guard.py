"""Retention startup guard (ADR-014): spiderforge raw retention may run
alongside the uploader only in the outbox-aware mode — days>0 without the
mode flag still means blind deletes and must refuse to start."""

from __future__ import annotations

import pytest

from arachne.ingest.uploader import (
    OUTBOX_AWARE_MODE,
    RETENTION_GUARD_ENV,
    RETENTION_MODE_ENV,
    assert_retention_safe,
)


@pytest.fixture(autouse=True)
def _clean_retention_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(RETENTION_GUARD_ENV, raising=False)
    monkeypatch.delenv(RETENTION_MODE_ENV, raising=False)


def test_passes_when_days_unset() -> None:
    assert_retention_safe()  # must not raise


@pytest.mark.parametrize("days", ["0", ""])
def test_passes_when_retention_disabled(monkeypatch: pytest.MonkeyPatch, days: str) -> None:
    monkeypatch.setenv(RETENTION_GUARD_ENV, days)
    assert_retention_safe()


def test_passes_in_outbox_aware_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(RETENTION_GUARD_ENV, "7")
    monkeypatch.setenv(RETENTION_MODE_ENV, OUTBOX_AWARE_MODE)
    assert_retention_safe()


def test_refuses_days_without_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(RETENTION_GUARD_ENV, "7")
    with pytest.raises(RuntimeError, match="outbox_aware"):
        assert_retention_safe()


def test_refuses_unknown_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(RETENTION_GUARD_ENV, "7")
    monkeypatch.setenv(RETENTION_MODE_ENV, "blind")
    with pytest.raises(RuntimeError, match="outbox_aware"):
        assert_retention_safe()
