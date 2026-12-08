"""Structured error envelope and exception handlers (``contracts/errors.md``).

Every failing endpoint answers with the frozen envelope
``{code, message, details}`` — never a traceback, never 200-with-error-body.
Handlers map the ``packages/common`` error types onto their HTTP statuses,
convert FastAPI's ``RequestValidationError`` into the 400 ``VALIDATION_ERROR``
envelope (there is no 422 anywhere in the api-http contract), and collapse
anything unclassified into the fixed generic 500 with the traceback logged
server-side only.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from common.errors import (
    ErrorCode,
    ErrorDetail,
    ErrorEnvelope,
    QuickstartError,
    internal_error_envelope,
)
from common.logging import log_scope

_LOGGER = logging.getLogger(__name__)


def _field_path(loc: tuple[int | str, ...]) -> str:
    """Return the request field a validation error refers to (prefixes stripped)."""
    parts = [str(item) for item in loc]
    if parts and parts[0] in {"body", "path", "query"}:
        parts = parts[1:]
    return ".".join(parts) or "body"


def _validation_envelope(exc: RequestValidationError) -> dict[str, Any]:
    """Return the 400 VALIDATION_ERROR envelope, one detail per failing field."""
    details = [
        ErrorDetail(
            field=_field_path(error.get("loc", ())), message=str(error.get("msg", "Invalid value"))
        )
        for error in exc.errors()
    ]
    envelope = ErrorEnvelope(
        code=ErrorCode.VALIDATION_ERROR,
        message="Request validation failed",
        details=details or None,
    )
    return envelope.model_dump(mode="json")


def register_exception_handlers(app: FastAPI) -> None:
    """Install the envelope-producing exception handlers on ``app``."""

    @app.exception_handler(QuickstartError)
    async def handle_quickstart_error(request: Request, exc: QuickstartError) -> JSONResponse:
        """Map the common error hierarchy onto its envelope and HTTP status."""
        return JSONResponse(
            status_code=exc.http_status, content=exc.envelope().model_dump(mode="json")
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Request-validation failures are 400 VALIDATION_ERROR, never 422."""
        return JSONResponse(status_code=400, content=_validation_envelope(exc))

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        """Unclassified failures become the fixed generic 500 envelope."""
        with log_scope():
            _LOGGER.exception(
                "unhandled exception",
                extra={"path": request.url.path, "method": request.method},
            )
        return JSONResponse(
            status_code=500, content=internal_error_envelope().model_dump(mode="json")
        )
