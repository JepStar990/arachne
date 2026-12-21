"""Entity mapping for object paths (ADR-004).

One deterministic mapping from the stored content_type to the path-level
entity. The mapping is a published constant with unit tests; the SQL trigger
deliberately does NOT duplicate it (entity stays NULL in the outbox until the
uploader resolves it — one source of truth).
"""

from __future__ import annotations

#: Path extension per entity; the stored bytes are always gzip (ADR-004).
ENTITY_EXTENSION = {
    "html": "html.gz",
    "json": "json.gz",
    "feed": "xml.gz",
    "xml": "xml.gz",
    "other": "bin.gz",
}


def entity_from_content_type(content_type: str | None) -> str:
    """Normalize a raw_pages.content_type into an entity bucket.

    Normalization strips parameters and lowercases first; the specific
    matches win over the generic suffixes (atom feeds are xml, not feed).
    """
    if not content_type:
        return "other"
    ct = content_type.split(";", 1)[0].strip().lower()
    if "atom" in ct or "rss" in ct:
        return "feed"
    if ct == "application/json" or ct.endswith("+json"):
        return "json"
    if ct == "text/html":
        return "html"
    if ct == "text/xml" or ct == "application/xml" or ct.endswith("+xml"):
        return "xml"
    return "other"
