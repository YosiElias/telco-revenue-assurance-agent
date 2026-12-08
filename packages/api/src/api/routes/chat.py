"""Chat session, message and agent-turn routes (``api-http``)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request

from api import openapi_texts
from api.agent.context import messages_to_writes, rebuild_llm_messages
from api.agent.loop import run_agent_turn
from api.schemas import (
    ChatMessage,
    ChatSession,
    ChatSessionDetail,
    ChatTurnRequest,
    ChatTurnResponse,
    Error,
    TokenUsage,
    ToolEvent,
)
from api.state import get_data_service, get_state
from common.errors import NotFoundError
from common.logging import log_scope
from data import ChatMessageRecord, ChatSessionRecord, DataService

router = APIRouter()

_SESSION_ID_DESCRIPTION = "Chat session identifier."

#: The title is derived server-side from the first user message (first 80
#: characters); the data-api has no title write path, so it is derived at
#: read time and stays null until the first turn.
TITLE_MAX_CHARS = 80


def _database_unavailable_response() -> dict[str, object]:
    """Return the 503 response declaration shared by data-backed routes."""
    return {
        "model": Error,
        "description": openapi_texts.DATABASE_UNAVAILABLE_DESCRIPTION,
        "content": {"application/json": {"example": openapi_texts.DATABASE_UNAVAILABLE_EXAMPLE}},
    }


def _internal_error_response() -> dict[str, object]:
    """Return the 500 response declaration shared by every route."""
    return {
        "model": Error,
        "description": openapi_texts.INTERNAL_ERROR_DESCRIPTION,
        "content": {"application/json": {"example": openapi_texts.INTERNAL_ERROR_EXAMPLE}},
    }


@router.post(
    "/api/v1/chat/sessions",
    status_code=201,
    openapi_extra={"description": openapi_texts.CREATE_CHAT_SESSION_DESCRIPTION},
    responses={
        "201": {
            "description": openapi_texts.CREATE_CHAT_SESSION_201_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.CREATE_CHAT_SESSION_201_EXAMPLE}
            },
        },
        "503": _database_unavailable_response(),
        "500": _internal_error_response(),
    },
)
async def create_chat_session(
    service: DataService = Depends(get_data_service),
) -> ChatSession:
    """Create a new chat session (title null until the first turn)."""
    session = await service.create_chat_session()
    return _session_view(session, ())


@router.get(
    "/api/v1/chat/sessions",
    openapi_extra={"description": openapi_texts.LIST_CHAT_SESSIONS_DESCRIPTION},
    responses={
        "200": {
            "description": openapi_texts.LIST_CHAT_SESSIONS_200_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.LIST_CHAT_SESSIONS_200_EXAMPLE}
            },
        },
        "503": _database_unavailable_response(),
        "500": _internal_error_response(),
    },
)
async def list_chat_sessions(
    service: DataService = Depends(get_data_service),
) -> list[ChatSession]:
    """List chat sessions, most recent first (titles derived)."""
    sessions = await service.list_chat_sessions()
    views: list[ChatSession] = []
    for session in sessions:
        if session.title is None:
            messages = await service.list_chat_messages(session.session_id)
            views.append(_session_view(session, messages))
        else:
            views.append(_session_view(session, ()))
    return views


@router.get(
    "/api/v1/chat/sessions/{session_id}",
    openapi_extra={"description": openapi_texts.GET_CHAT_SESSION_DESCRIPTION},
    responses={
        "200": {
            "description": openapi_texts.GET_CHAT_SESSION_200_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.GET_CHAT_SESSION_200_EXAMPLE}
            },
        },
        "400": {
            "model": Error,
            "description": openapi_texts.GET_CHAT_SESSION_400_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.SESSION_UUID_VALIDATION_EXAMPLE}
            },
        },
        "404": {
            "model": Error,
            "description": openapi_texts.GET_CHAT_SESSION_404_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.CHAT_SESSION_NOT_FOUND_EXAMPLE}
            },
        },
        "503": _database_unavailable_response(),
        "500": _internal_error_response(),
    },
)
async def get_chat_session(
    session_id: Annotated[UUID, Path(description=_SESSION_ID_DESCRIPTION)],
    service: DataService = Depends(get_data_service),
) -> ChatSessionDetail:
    """One chat session with its full message list (append order)."""
    session = await service.get_chat_session(session_id)
    if session is None:
        raise NotFoundError("Chat session not found")
    messages = await service.list_chat_messages(session_id)
    return ChatSessionDetail(
        session=_session_view(session, messages),
        messages=[ChatMessage.model_validate(message.model_dump()) for message in messages],
    )


@router.post(
    "/api/v1/chat/sessions/{session_id}/messages",
    openapi_extra={
        "description": openapi_texts.SEND_CHAT_MESSAGE_DESCRIPTION,
        "requestBody": {
            "content": {
                "application/json": {"example": openapi_texts.SEND_CHAT_MESSAGE_REQUEST_EXAMPLE}
            }
        },
    },
    responses={
        "200": {
            "description": openapi_texts.SEND_CHAT_MESSAGE_200_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.SEND_CHAT_MESSAGE_200_EXAMPLE}
            },
        },
        "400": {
            "model": Error,
            "description": openapi_texts.SEND_CHAT_MESSAGE_400_DESCRIPTION,
            "content": {"application/json": {"example": openapi_texts.CONTENT_VALIDATION_EXAMPLE}},
        },
        "404": {
            "model": Error,
            "description": openapi_texts.GET_CHAT_SESSION_404_DESCRIPTION,
            "content": {
                "application/json": {"example": openapi_texts.CHAT_SESSION_NOT_FOUND_EXAMPLE}
            },
        },
        "503": {
            "model": Error,
            "description": openapi_texts.SEND_CHAT_MESSAGE_503_DESCRIPTION,
            "content": {"application/json": {"example": openapi_texts.OGX_UNAVAILABLE_EXAMPLE}},
        },
        "500": _internal_error_response(),
    },
)
async def send_chat_message(
    session_id: Annotated[UUID, Path(description=_SESSION_ID_DESCRIPTION)],
    message: ChatTurnRequest,
    request: Request,
    service: DataService = Depends(get_data_service),
) -> ChatTurnResponse:
    """Run one synchronous agent turn and return the answer plus tool history."""
    state = get_state(request)
    if await service.get_chat_session(session_id) is None:
        raise NotFoundError("Chat session not found")
    history = rebuild_llm_messages(await service.list_chat_messages(session_id))
    with log_scope():
        result = await run_agent_turn(
            llm=state.llm,
            tools=state.tools,
            history=history,
            user_content=message.content,
            max_iterations=state.settings.agent_max_iterations,
            turn_deadline_seconds=state.settings.agent_turn_deadline_seconds,
        )
    persisted = await service.append_chat_messages(
        session_id, messages_to_writes(result.turn_messages)
    )
    return ChatTurnResponse(
        session_id=session_id,
        user_message_id=persisted[0].message_id,
        assistant_message_id=persisted[-1].message_id,
        answer=result.answer,
        truncated=result.truncated,
        tool_events=[
            ToolEvent(
                tool_name=event.tool_name,
                arguments=event.arguments,
                status=event.status,
                duration_ms=event.duration_ms,
                error=event.error,
                result=event.result,
            )
            for event in result.tool_events
        ],
        usage=TokenUsage(
            prompt_tokens=result.usage.prompt_tokens,
            completion_tokens=result.usage.completion_tokens,
            total_tokens=result.usage.total_tokens,
            llm_calls=result.usage.llm_calls,
        ),
        created_at=state.clock.now(),
    )


def _session_view(session: ChatSessionRecord, messages: Sequence[ChatMessageRecord]) -> ChatSession:
    """Map a session record, deriving the title from the first user message."""
    title = session.title
    if title is None:
        for record in messages:
            if record.role == "user":
                title = record.content[:TITLE_MAX_CHARS]
                break
    return ChatSession(
        session_id=session.session_id,
        title=title,
        created_at=session.created_at,
        updated_at=session.updated_at,
    )
