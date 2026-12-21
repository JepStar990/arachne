"""ingestion_outbox + raw_pages AFTER INSERT trigger

Creates the arachne ingestion ledger in the spiderforge database. The trigger
emits one PENDING outbox row per raw_pages insert, atomically with the source
row (ADR-003) — zero spiderforge code changes.

The idempotency_key is sha256(source|url|content_hash): (url, content_hash)
already uniquely identifies the content version in raw_pages, and leaving
captured_at out keeps SQL/Python timestamp parity from becoming a correctness
hazard. The key's role is cross-table identity for reconstruction dedupe.

``revision`` supports the poisoned-blob retry path (ADR-004): a poisoned blob
burns its path, so the re-armed retry needs a NEW record_id. The anti-join
re-arms QUARANTINED rows as revision+1 (new uuid); COMMITTED and FAILED rows
are never re-armed by reconciliation (FAILED needs operator intervention).

The trigger swallows unique_violation: a trigger failure must never abort a
spiderforge write. If the outbox insert fails for any key-related reason, the
reconciling anti-join re-emits the row later (ADR-003).

Revision ID: 0001_ingestion_outbox
Revises:
Create Date: 2026-12-21
"""
from alembic import op
import sqlalchemy as sa

revision = "0001_ingestion_outbox"
down_revision = None
branch_labels = None
depends_on = None

STATUSES = (
    "PENDING",
    "PROCESSING",
    "UPLOADED",
    "VERIFIED",
    "COMMITTED",
    "RETRYING",
    "FAILED",
    "QUARANTINED",
)


def upgrade() -> None:
    op.create_table(
        "ingestion_outbox",
        sa.Column("id", sa.Uuid(), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("raw_pages_id", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("upload_run_id", sa.Uuid(), nullable=True),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("entity", sa.String(16), nullable=True),
        sa.Column("source_url", sa.String(2048), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("body_size", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(128), nullable=True),
        sa.Column("content_encoding", sa.String(16), nullable=False,
                  server_default="gzip"),
        sa.Column("scraper_version", sa.String(64), nullable=True),
        sa.Column("uploader_version", sa.String(64), nullable=True),
        sa.Column("schema_version", sa.String(16), nullable=True),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_owner", sa.String(64), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("storage_path", sa.String(1024), nullable=True),
        sa.Column("etag", sa.String(64), nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING','PROCESSING','UPLOADED','VERIFIED','COMMITTED',"
            "'RETRYING','FAILED','QUARANTINED')",
            name="ck_ingestion_outbox_status",
        ),
    )
    op.create_index(
        "ix_ingestion_outbox_status_next_attempt",
        "ingestion_outbox",
        ["status", "next_attempt_at"],
    )
    op.create_index(
        "ix_ingestion_outbox_source_captured",
        "ingestion_outbox",
        ["source", "captured_at"],
    )
    # Anti-join lookups scan by raw_pages_id; revisions are unique per page.
    op.create_index(
        "ix_ingestion_outbox_raw_pages_id", "ingestion_outbox", ["raw_pages_id"]
    )
    op.create_unique_constraint(
        "uq_ingestion_outbox_raw_pages_revision",
        "ingestion_outbox",
        ["raw_pages_id", "revision"],
    )
    op.create_index(
        "ix_ingestion_outbox_idempotency_key", "ingestion_outbox", ["idempotency_key"]
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION arachne_outbox_insert()
        RETURNS trigger AS $$
        BEGIN
          INSERT INTO ingestion_outbox (
            raw_pages_id, revision, source, source_url, captured_at,
            payload_sha256, body_size, content_type, idempotency_key
          ) VALUES (
            NEW.id, 0, NEW.site_slug, NEW.url, NEW.fetched_at,
            NEW.content_hash, NEW.body_size, NEW.content_type,
            encode(
              sha256(convert_to(
                NEW.site_slug || '|' || NEW.url || '|' || NEW.content_hash, 'UTF8'
              )),
              'hex'
            )
          )
          ON CONFLICT (raw_pages_id, revision) DO NOTHING;
          RETURN NEW;
        EXCEPTION WHEN unique_violation THEN
          -- Never abort a spiderforge write (ADR-003): the reconciling
          -- anti-join re-emits any row the trigger could not enqueue.
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER arachne_raw_pages_ingestion
        AFTER INSERT ON raw_pages
        FOR EACH ROW EXECUTE FUNCTION arachne_outbox_insert();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS arachne_raw_pages_ingestion ON raw_pages")
    op.execute("DROP FUNCTION IF EXISTS arachne_outbox_insert()")
    op.drop_table("ingestion_outbox")
