"""Application settings — pydantic-settings with the ARACHNE_ env prefix.

Mirrors the spiderforge idiom: one ``BaseSettings`` class, env-file support,
sane defaults for the local-first deployment.
"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ARACHNE_", env_file=".env", extra="ignore")

    debug: bool = False
    log_level: str = "INFO"

    # The spiderforge operational database (arachne owns the ingestion_outbox
    # table inside it; see ADR-003 and ADR-010).
    database_url: str = (
        "postgresql+asyncpg://spiderforge:spiderforge@localhost:5432/spiderforge"
    )

    # Azure identity — certificate credential for the local uploader (ADR-006).
    # None means "no credential configured" (check-auth and storage calls fail
    # loudly rather than silently falling back to shared keys).
    account_url: str | None = None
    tenant_id: str | None = None
    client_id: str | None = None
    cert_path: Path | None = None
    azurite_connection_string: str | None = None

    container_raw: str = "raw"
    container_quarantine: str = "quarantine"
    container_manifests: str = "manifests"
    container_control: str = "control"

    # Uploader loop (Phase 2).
    uploader_concurrency: int = 4
    poll_interval_s: float = 5.0
    lease_duration_s: int = 120
    max_attempts: int = 8
    batch_size: int = 100

    # Manifests (ADR-005: active append blobs, compacted block blobs).
    manifest_flush_records: int = 500
    manifest_flush_interval_s: float = 60.0

    # External heartbeat cadence (ADR-009).
    heartbeat_interval_s: int = 300

    # Fast-fail network bounds for storage calls: a hung connection must not
    # wedge the uploader or the daily reconcile (issue #5).
    storage_connection_timeout_s: int = 20
    storage_read_timeout_s: int = 60

    # pg_dump for the control-plane backup (ADR-009). This box runs Postgres
    # from extracted packages; the binary needs its lib dir on LD_LIBRARY_PATH.
    pg_dump_path: str = "pg_dump"
    pg_lib_path: str | None = None
