"""ORM row for ingestion_outbox.

DDL is owned by the alembic migration (0001_ingestion_outbox) — this class
exists for queries and updates, never for schema creation.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Integer, String, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class OutboxStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    UPLOADED = "UPLOADED"
    VERIFIED = "VERIFIED"
    COMMITTED = "COMMITTED"
    RETRYING = "RETRYING"
    FAILED = "FAILED"
    QUARANTINED = "QUARANTINED"


class IngestionOutboxRow(Base):
    __tablename__ = "ingestion_outbox"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','UPLOADED','VERIFIED','COMMITTED',"
            "'RETRYING','FAILED','QUARANTINED')",
            name="ck_ingestion_outbox_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    raw_pages_id: Mapped[int] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(Integer)
    run_id: Mapped[UUID | None] = mapped_column(Uuid)
    upload_run_id: Mapped[UUID | None] = mapped_column(Uuid)
    source: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str | None] = mapped_column(String(16))
    source_url: Mapped[str] = mapped_column(String(2048))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload_sha256: Mapped[str] = mapped_column(String(64))
    body_size: Mapped[int] = mapped_column(BigInteger)
    content_type: Mapped[str | None] = mapped_column(String(128))
    content_encoding: Mapped[str] = mapped_column(String(16))
    scraper_version: Mapped[str | None] = mapped_column(String(64))
    uploader_version: Mapped[str | None] = mapped_column(String(64))
    schema_version: Mapped[str | None] = mapped_column(String(16))
    idempotency_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    ingested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    storage_path: Mapped[str | None] = mapped_column(String(1024))
    etag: Mapped[str | None] = mapped_column(String(64))
