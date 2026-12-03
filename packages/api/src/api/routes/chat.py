"""Public synchronous chat request/reply route."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Path, Request
from fastapi.responses import StreamingResponse

from common.errors import ErrorCode, ErrorEnvelope, ServiceError, UpstreamError
from common.logging import get_request_id

from ..services.chat import (
    ChatMessageRequest,
    ChatMessageResponse,
    ChatService,
    ChatStreamEvent,
)

CHAT_DEADLINE_SECONDS = 120.0

router = APIRouter(tags=["Chat"])

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorEnvelope, "description": "The request failed validation."},
    401: {"model": ErrorEnvelope, "description": "Authentication is required."},
    403: {"model": ErrorEnvelope, "description": "The caller is not authorized."},
    409: {"model": ErrorEnvelope, "description": "The request ID conflicts with a prior message."},
    500: {"model": ErrorEnvelope, "description": "The request could not be completed."},
    503: {"model": ErrorEnvelope, "description": "A required service is temporarily unavailable."},
}


def _service(request: Request) -> ChatService:
    return cast(ChatService, request.app.state.chat_service)


@router.post(
    "/chat/sessions/{session_id}/messages",
    operation_id="sendChatMessage",
    summary="Send a message to one durable agent session",
    description=(
        "The first message materializes the specified session in OGX PostgreSQL state; "
        "later messages continue only that same session. The backend passes the "
        "session_id and current selected scoring run to OGX, and does not choose a "
        "session or run on the caller's behalf."
    ),
    response_model=ChatMessageResponse,
    responses=_ERROR_RESPONSES,
    openapi_extra={
        "x-side-effects": (
            "Writes conversation state for the path session_id. Reusing request_id with "
            "identical message and selected-run context returns the original response; "
            "reusing it with different message content or selected-run context returns "
            "IDEMPOTENCY_CONFLICT."
        ),
        "x-error-codes": [
            "VALIDATION_ERROR",
            "AUTHENTICATION_OR_AUTHORIZATION",
            "IDEMPOTENCY_CONFLICT",
            "UPSTREAM_UNAVAILABLE",
            "INTERNAL_ERROR",
        ],
        "x-timeouts-and-retries": (
            "Hard deadline is 120 seconds; there is no latency SLA. A client may retry "
            "UPSTREAM_UNAVAILABLE at most twice with exponential backoff from 1 to 8 "
            "seconds and must reuse request_id."
        ),
        "x-ordering": (
            "Requests for one session are serialized; independent sessions may run concurrently."
        ),
        "x-versioning": "/api/v1; breaking request or response changes require /api/v2.",
    },
)
async def send_chat_message(
    session_id: Annotated[
        UUID,
        Path(description="UUID chosen by the client and retained to resume this conversation."),
    ],
    body: ChatMessageRequest,
    request: Request,
) -> ChatMessageResponse:
    try:
        async with asyncio.timeout(CHAT_DEADLINE_SECONDS):
            return await _service(request).send_message(
                session_id=session_id,
                request_id=body.request_id,
                message=body.message,
                selected_run_id=body.selected_run_id,
            )
    except TimeoutError as exc:
        raise UpstreamError(
            ErrorCode.UPSTREAM_UNAVAILABLE,
            "The chat request exceeded its response deadline.",
            retryable=True,
        ) from exc


@router.post(
    "/chat/sessions/{session_id}/messages/stream",
    operation_id="streamChatMessage",
    summary="Send a message and stream sanitized tool progress",
    description=(
        "Creates the same durable chat response as the JSON endpoint while streaming "
        "allowlisted tool names and statuses. Tool arguments and results remain private."
    ),
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Server-sent events containing tool progress and the final response.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        },
        **_ERROR_RESPONSES,
    },
    openapi_extra={
        "x-side-effects": (
            "Same durable side effects and idempotency semantics as sendChatMessage."
        ),
        "x-error-codes": [
            "VALIDATION_ERROR",
            "AUTHENTICATION_OR_AUTHORIZATION",
            "IDEMPOTENCY_CONFLICT",
            "UPSTREAM_UNAVAILABLE",
            "INTERNAL_ERROR",
        ],
        "x-timeouts-and-retries": (
            "Hard deadline is 120 seconds. Initial HTTP failures may be retried with the "
            "same request_id; events after the stream starts are terminal."
        ),
        "x-ordering": "Tool events are ordered as OGX emits them; the response event is final.",
        "x-versioning": "/api/v1; breaking event changes require /api/v2.",
    },
)
async def stream_chat_message(
    session_id: Annotated[
        UUID,
        Path(description="UUID chosen by the client and retained to resume this conversation."),
    ],
    body: ChatMessageRequest,
    request: Request,
) -> StreamingResponse:
    async def event_stream() -> AsyncIterator[str]:
        try:
            async with asyncio.timeout(CHAT_DEADLINE_SECONDS):
                async for event in _service(request).stream_message(
                    session_id=session_id,
                    request_id=body.request_id,
                    message=body.message,
                    selected_run_id=body.selected_run_id,
                ):
                    yield _server_sent_event(event)
        except ServiceError as exc:
            yield _server_sent_event(
                ChatStreamEvent(
                    type="error",
                    error=exc.to_rest_envelope(get_request_id() or ""),
                )
            )
        except Exception:
            failure = ServiceError(
                ErrorCode.INTERNAL_ERROR,
                "The chat stream could not be completed.",
            )
            yield _server_sent_event(
                ChatStreamEvent(
                    type="error",
                    error=failure.to_rest_envelope(get_request_id() or ""),
                )
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _server_sent_event(event: ChatStreamEvent) -> str:
    return f"data: {event.model_dump_json(exclude_none=True)}\n\n"
