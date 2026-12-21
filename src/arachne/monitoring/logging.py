"""Structured logging — a mirror of spiderforge.monitoring.logging.

JSON lines to stdout with a correlation id bound per record so that arachne
and spiderforge journal entries can be joined on ``correlation_id``.
"""

from __future__ import annotations

import logging
import sys
import uuid
from typing import cast

import structlog
from structlog.contextvars import bind_contextvars, clear_contextvars

log = structlog.get_logger()


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stdout)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level)),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
    structlog.stdlib.recreate_defaults(log_level=logging.getLevelName(level))


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(name))


def bind_record(record_id: str, source: str | None = None) -> None:
    bind_contextvars(record_id=record_id, source=source, correlation_id=uuid.uuid4().hex[:12])


def clear_record() -> None:
    clear_contextvars()
