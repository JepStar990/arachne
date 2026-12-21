"""The ingestion outbox engine (ADR-003).

Claim semantics are deliberately strict: claims and transitions are
owner-conditional, leases expire by the database clock, and the enqueue paths
use the complete anti-join — the rolling window is a lightweight catch-up only,
never the recovery mechanism.
"""

from arachne.outbox.claim import claim_batch, renew_lease
from arachne.outbox.enqueue import enqueue_missing, enqueue_recent
from arachne.outbox.models import IngestionOutboxRow, OutboxStatus
from arachne.outbox.reaper import reap_stale
from arachne.outbox.transitions import (
    backoff_delay,
    mark_committed,
    mark_failed,
    mark_quarantined,
    mark_retrying,
    mark_uploaded,
    mark_verified,
)

__all__ = [
    "IngestionOutboxRow",
    "OutboxStatus",
    "backoff_delay",
    "claim_batch",
    "enqueue_missing",
    "enqueue_recent",
    "mark_committed",
    "mark_failed",
    "mark_quarantined",
    "mark_retrying",
    "mark_uploaded",
    "mark_verified",
    "reap_stale",
    "renew_lease",
]
