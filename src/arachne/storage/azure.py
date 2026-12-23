"""Azure implementation of StorageClient (ADR-001: Blob API only, never the
Data Lake SDK — Azurite has no HNS and the real account is reached the same
way).

Credentials (ADR-006): either the Azurite emulator connection string (local
dev and CI) or the Entra certificate credential. There is no shared-key path
in production by construction.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.identity.aio import CertificateCredential
from azure.storage.blob.aio import (
    BlobClient,
    BlobServiceClient,
    ContainerClient,
)

from arachne.config.settings import Settings
from arachne.storage.base import BlobInfo, CreateResult


class ConfigError(RuntimeError):
    pass


#: API version pinned for Azurite connections — the emulator lags the SDK's
#: newest service version, so the emulator path never drifts ahead of it.
AZURITE_API_VERSION = "2024-08-04"


class BlobStorageClient:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._credential: CertificateCredential | None = None
        if settings.azurite_connection_string:
            self._service: BlobServiceClient = BlobServiceClient.from_connection_string(
                settings.azurite_connection_string,
                api_version=AZURITE_API_VERSION,
                connection_timeout=settings.storage_connection_timeout_s,
                read_timeout=settings.storage_read_timeout_s,
            )
        elif (
            settings.account_url
            and settings.tenant_id
            and settings.client_id
            and settings.cert_path
        ):
            credential = CertificateCredential(
                tenant_id=settings.tenant_id,
                client_id=settings.client_id,
                certificate_path=str(settings.cert_path),
            )
            self._credential = credential
            self._service = BlobServiceClient(
                account_url=settings.account_url,
                credential=credential,
                connection_timeout=settings.storage_connection_timeout_s,
                read_timeout=settings.storage_read_timeout_s,
            )
        else:
            raise ConfigError(
                "no storage credentials configured: set ARACHNE_AZURITE_CONNECTION_STRING "
                "or ARACHNE_ACCOUNT_URL + ARACHNE_TENANT_ID + ARACHNE_CLIENT_ID + ARACHNE_CERT_PATH"
            )

    def _container(self, container: str) -> ContainerClient:
        return self._service.get_container_client(container)

    def _blob(self, container: str, path: str) -> BlobClient:
        return self._service.get_blob_client(container=container, blob=path)

    async def check_auth(self) -> None:
        # Data-plane ping: list one entry of the raw container. Container
        # properties are management-plane and deliberately not in the
        # uploader's custom role (ADR-006).
        async for _ in self._container(self._settings.container_raw).list_blobs(
            results_per_page=1
        ):
            break

    async def create_blob(
        self,
        container: str,
        path: str,
        data: bytes,
        *,
        metadata: dict[str, str],
        content_type: str = "application/gzip",
    ) -> CreateResult:
        blob = self._blob(container, path)
        try:
            response = await blob.upload_blob(
                data,
                overwrite=False,  # If-None-Match: * (ADR-004)
                metadata=metadata,
                content_type=content_type,
                max_concurrency=1,
            )
        except ResourceExistsError:
            return CreateResult(created=False)
        return CreateResult(created=True, etag=response.get("etag"))

    async def download_blob(self, container: str, path: str) -> AsyncIterator[bytes]:
        blob = self._blob(container, path)
        stream = await blob.download_blob(max_concurrency=1)
        async for chunk in stream.chunks():
            yield chunk

    async def get_properties(self, container: str, path: str) -> BlobInfo:
        blob = self._blob(container, path)
        props = await blob.get_blob_properties()
        return BlobInfo(
            name=path,
            size=props.size,
            metadata=dict(props.metadata or {}),
            tier=getattr(props, "blob_tier", None),
            etag=props.etag,
        )

    async def set_metadata(self, container: str, path: str, metadata: dict[str, str]) -> None:
        blob = self._blob(container, path)
        await blob.set_blob_metadata(metadata=metadata)

    async def write_blob(
        self,
        container: str,
        path: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        blob = self._blob(container, path)
        await blob.upload_blob(data, overwrite=True, content_type=content_type, max_concurrency=1)

    async def append_manifest(self, container: str, path: str, lines: bytes) -> None:
        blob = self._blob(container, path)
        try:
            await blob.append_block(lines)
        except ResourceNotFoundError:
            await blob.create_append_blob(content_type="application/x-ndjson")
            await blob.append_block(lines)

    async def list_blobs(self, container: str, prefix: str) -> AsyncIterator[BlobInfo]:
        async for props in self._container(container).list_blobs(
            name_starts_with=prefix, include=["metadata"]
        ):
            yield BlobInfo(
                name=props.name,
                size=props.size,
                metadata=dict(props.metadata or {}),
                tier=getattr(props, "blob_tier", None),
            )

    async def close(self) -> None:
        await self._service.close()
        if self._credential is not None:
            await self._credential.close()
