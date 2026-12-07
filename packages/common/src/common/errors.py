"""Exception hierarchy and the structured error envelope.

Implements ``contracts/errors.md``: every HTTP error response is exactly the
``{code, message, details}`` envelope, every code comes from the table below,
and every component raises the types from this module — never a bare
``Exception``.

Mapping (code -> HTTP status):

============ =================== =========
Code         HTTP                Retryable
============ =================== =========
VALIDATION_ERROR 400                no
NOT_FOUND        404                no
UPSTREAM_UNAVAILABLE 503            yes (the only retryable code)
INTERNAL_ERROR   500                no
============ =================== =========

Unexpected errors that reach a request boundary unclassified become
``INTERNAL_ERROR`` with the fixed generic message; the traceback is logged
server-side only (see :mod:`common.logging`).
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum

from common.models import BaseModel


class ErrorCode(StrEnum):
    """Stable machine-readable error codes from contracts/errors.md."""

    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class UpstreamDependency(StrEnum):
    """The dependency a 503 UPSTREAM_UNAVAILABLE envelope blames.

    Values are the ``details[0].field`` names frozen in contracts/errors.md.
    """

    DATABASE = "database"
    OGX = "ogx"
    CHURN_MODEL = "churn-model"
    FRAUD_MODEL = "fraud-model"
    QOE_MODEL = "qoe-model"


class ErrorDetail(BaseModel):
    """One structured detail entry: a failing field or a failing dependency."""

    field: str
    message: str


class ErrorEnvelope(BaseModel):
    """The exact JSON shape of every error response (contracts/errors.md §1)."""

    code: ErrorCode
    message: str
    details: list[ErrorDetail] | None = None


class QuickstartError(Exception):
    """Base for every error this application raises deliberately.

    Subclasses carry the :attr:`code` / :attr:`http_status` pair so an HTTP
    layer can map any of them onto the envelope without inspecting types one by
    one. ``details`` is ``None`` unless the failure has structured specifics.
    """

    code: ErrorCode
    http_status: int

    def __init__(self, message: str, *, details: Sequence[ErrorDetail] | None = None) -> None:
        """Store the human summary and optional structured details."""
        super().__init__(message)
        self.message = message
        self.details: list[ErrorDetail] | None = list(details) if details else None

    def envelope(self) -> ErrorEnvelope:
        """Build the wire envelope for this error."""
        return ErrorEnvelope(code=self.code, message=self.message, details=self.details)


class ValidationError(QuickstartError):
    """A request body, path, query parameter, or filter/field name is invalid.

    Distinct from ``pydantic.ValidationError`` (a parsing failure): this type is
    raised deliberately by application code — e.g. an unknown whitelisted
    filter or field name (contracts/data-api.md). Both map to HTTP 400.
    """

    code = ErrorCode.VALIDATION_ERROR
    http_status = 400


class NotFoundError(QuickstartError):
    """A referenced resource does not exist (unknown run_id, session_id, ...)."""

    code = ErrorCode.NOT_FOUND
    http_status = 404


class UpstreamUnavailableError(QuickstartError):
    """A dependency (database, OGX, a model endpoint) is unreachable or timed out.

    The failing dependency becomes ``details[0].field`` so the frontend can
    tell *which* dependency failed. The only retryable error class: clients
    retry 503 with backoff, never 4xx.
    """

    code = ErrorCode.UPSTREAM_UNAVAILABLE
    http_status = 503

    def __init__(self, dependency: UpstreamDependency, message: str) -> None:
        """Record the failing dependency alongside the human summary."""
        super().__init__(message, details=[ErrorDetail(field=dependency.value, message=message)])
        self.dependency = dependency


class InternalError(QuickstartError):
    """An unexpected server-side failure not classified above."""

    code = ErrorCode.INTERNAL_ERROR
    http_status = 500


_INTERNAL_ERROR_MESSAGE = "Unexpected server error"


def internal_error_envelope() -> ErrorEnvelope:
    """Return the fixed generic 500 envelope — never carries internals to a client."""
    return ErrorEnvelope(
        code=ErrorCode.INTERNAL_ERROR,
        message=_INTERNAL_ERROR_MESSAGE,
        details=None,
    )
