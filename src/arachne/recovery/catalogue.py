"""Catalogue reconstruction from blob metadata alone (ADR-009).

This is the disaster-recovery backbone: enumerate ``raw/`` WITH metadata and
rebuild the ingestion catalogue without PostgreSQL, the manifest writer, or
the scraper checkout. Incomplete metadata is flagged, never dropped (ADR-013);
duplicates by idempotency_key are surfaced so verified copies win.
"""

from dataclasses import dataclass, field

from arachne.contracts.metadata import MetadataParseResult, RecoveryMetadata, parse_blob_metadata
from arachne.storage.base import StorageClient

__all__ = [
    "CatalogueEntry",
    "ReconstructionReport",
    "reconstruct",
]


@dataclass
class CatalogueEntry:
    storage_path: str
    size: int
    tier: str | None
    metadata: RecoveryMetadata | None
    issues: list[str]

    @property
    def complete(self) -> bool:
        return self.metadata is not None and not self.issues

    @property
    def verified(self) -> bool:
        return self.metadata is not None and not self.issues and self.metadata.verified


@dataclass
class ReconstructionReport:
    entries: list[CatalogueEntry] = field(default_factory=list)

    @property
    def complete(self) -> list[CatalogueEntry]:
        return [
            e for e in self.entries if e.metadata is not None and not e.issues
        ]

    @property
    def incomplete(self) -> list[CatalogueEntry]:
        return [
            e for e in self.entries if e.metadata is None or e.issues
        ]

    @property
    def unverified(self) -> list[CatalogueEntry]:
        return [
            e
            for e in self.entries
            if e.metadata is not None and not e.issues and not e.metadata.verified
        ]

    @property
    def verified(self) -> list[CatalogueEntry]:
        return [
            e
            for e in self.entries
            if e.metadata is not None and not e.issues and e.metadata.verified
        ]

    def duplicates(self) -> dict[str, list[CatalogueEntry]]:
        """Logical records with more than one blob (idempotency_key groups).
        A poisoned revision 0 beside a committed revision 1 is expected;
        two verified blobs for one key would be a real anomaly."""
        groups: dict[str, list[CatalogueEntry]] = {}
        for entry in self.entries:
            if entry.metadata is None or entry.issues:
                continue
            groups.setdefault(entry.metadata.idempotency_key, []).append(entry)
        return {key: entries for key, entries in groups.items() if len(entries) > 1}

    def summarize(self) -> dict[str, int]:
        return {
            "blobs": len(self.entries),
            "complete": len(self.complete),
            "verified": len(self.verified),
            "unverified": len(self.unverified),
            "incomplete_flagged": len(self.incomplete),
            "duplicate_groups": len(self.duplicates()),
        }


async def reconstruct(
    storage: StorageClient, container: str, prefix: str = "raw/"
) -> ReconstructionReport:
    """List every object under ``prefix`` with its metadata and validate it.

    ADLS Gen2 hierarchical namespaces create ``hdi_isfolder`` marker blobs for
    directories — those are namespace plumbing, not archive objects, and are
    skipped so they never pollute the catalogue.
    """
    entries: list[CatalogueEntry] = []
    async for info in storage.list_blobs(container, prefix):
        if info.metadata.get("hdi_isfolder") == "true":
            continue
        parsed: MetadataParseResult = parse_blob_metadata(info.metadata)
        entries.append(
            CatalogueEntry(
                storage_path=info.name,
                size=info.size,
                tier=info.tier,
                metadata=parsed.record,
                issues=parsed.issues,
            )
        )
    return ReconstructionReport(entries=entries)
