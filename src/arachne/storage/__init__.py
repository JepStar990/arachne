"""Object storage seam.

``StorageClient`` is the protocol the uploader codes against; the Azure
implementation is the only production client (Blob API on an HNS account —
never the Data Lake SDK, per ADR-001), and the fake powers tests including
the catastrophic suite.
"""

from arachne.storage.azure import BlobStorageClient
from arachne.storage.base import BlobInfo, CreateResult, StorageClient

__all__ = ["BlobInfo", "BlobStorageClient", "CreateResult", "StorageClient"]
