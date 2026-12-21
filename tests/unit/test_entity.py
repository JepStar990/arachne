"""Entity mapping — the published constant (ADR-004)."""

import pytest

from arachne.ingest.entity import ENTITY_EXTENSION, entity_from_content_type


@pytest.mark.parametrize(
    ("content_type", "expected"),
    [
        (None, "other"),
        ("", "other"),
        ("text/html", "html"),
        ("text/html; charset=utf-8", "html"),
        ("application/json", "json"),
        ("application/ld+json", "json"),
        ("application/rss+xml", "feed"),
        ("application/atom+xml", "feed"),
        ("text/xml", "xml"),
        ("application/xml", "xml"),
        ("application/vnd.api+xml", "xml"),
        ("application/octet-stream", "other"),
        ("TEXT/HTML", "html"),
    ],
)
def test_entity_from_content_type(content_type: str | None, expected: str) -> None:
    assert entity_from_content_type(content_type) == expected


def test_every_entity_has_an_extension() -> None:
    assert set(ENTITY_EXTENSION) == {"html", "json", "feed", "xml", "other"}
    for ext in ENTITY_EXTENSION.values():
        assert ext.endswith(".gz")
