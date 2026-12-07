"""Structured JSON logging with correlation-id propagation.

One log format for every package: single-line JSON on stdout, readable by a
cluster log collector, correlatable across request paths and background jobs.

The contract (contracts/errors.md §3): when an unexpected error reaches the
request boundary, the full traceback, the request context, and a
server-generated correlation id are logged server-side — and none of it
reaches the client. This module provides the correlation id and the format;
the HTTP layer (packages/api) sets the id per request and calls
:func:`configure_logging` at startup.

The correlation id lives in a :mod:`contextvars` variable, so concurrent async
requests each carry their own id — a module-level global would cross
contaminate them.

Usage::

    configure_logging("INFO")
    with log_scope():
        logger.info("scoring run started", extra={"run_id": str(run_id)})

emits::

    {"timestamp": "...", "level": "INFO", "logger": "api.scoring.runner",
     "message": "scoring run started", "correlation_id": "...", "run_id": "..."}
"""

from __future__ import annotations

import contextlib
import contextvars
import datetime
import json
import logging
import uuid
from collections.abc import Iterator

_CORRELATION_ID = "correlation_id"

_correlation_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    _CORRELATION_ID, default=None
)

_RESERVED_RECORD_KEYS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


class JsonFormatter(logging.Formatter):
    """Render records as single-line JSON.

    Fixed keys: timestamp (ISO 8601 UTC), level, logger, message,
    correlation_id (read from the current context at format time). Every
    ``extra=`` key the caller attached is carried through, and ``exc_info``
    renders into an ``exception`` string.
    """

    def format(self, record: logging.LogRecord) -> str:
        """Render one record as a single-line JSON string."""
        payload: dict[str, object] = {
            "timestamp": datetime.datetime.fromtimestamp(
                record.created, tz=datetime.UTC
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            _CORRELATION_ID: _correlation_id_var.get(),
        }
        for key, value in record.__dict__.items():
            if key not in payload and key not in _RESERVED_RECORD_KEYS:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Install the JSON formatter on the root logger. Idempotent.

    Call once at process startup (FastAPI lifespan, Job ``__main__``) — never
    at import time. Replaces existing root handlers so uvicorn's defaults do
    not fight the JSON format.
    """
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())


def set_correlation_id(value: str) -> None:
    """Set the correlation id for the current async context."""
    _correlation_id_var.set(value)


def new_correlation_id() -> str:
    """Generate a fresh correlation id, set it, and return it."""
    value = uuid.uuid4().hex
    set_correlation_id(value)
    return value


def get_correlation_id() -> str | None:
    """Return the current context's correlation id, or None if unset."""
    return _correlation_id_var.get()


@contextlib.contextmanager
def log_scope(correlation_id: str | None = None) -> Iterator[None]:
    """Run a block under its own correlation id; restore the previous one after.

    Omit ``correlation_id`` to start a fresh one; pass an existing id to
    continue a request's correlation into a background task.
    """
    value = correlation_id if correlation_id is not None else uuid.uuid4().hex
    token = _correlation_id_var.set(value)
    try:
        yield
    finally:
        _correlation_id_var.reset(token)
