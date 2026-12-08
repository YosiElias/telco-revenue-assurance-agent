"""Response models mirroring the ``api-http`` contract's component schemas.

Every model is named after a named schema in ``contracts/openapi.yaml`` and
carries that schema's field descriptions verbatim, so the OpenAPI document
generated from these models is shape-identical to the frozen contract
(pinned by ``tests/test_openapi_contract.py``). Single-member value sets use
one-member Enums (Pydantic collapses single-member ``Literal`` types to a
``const`` key, which the contract does not use). The served document drops
the ``additionalProperties``/``title`` keys Pydantic attaches (see
``api.main._normalize_openapi_document``); at runtime these models still
reject unknown fields via ``common.models.BaseModel``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import ConfigDict, Field

from common.models import BaseModel

type JsonValue = str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None

ErrorStatusCode = Literal["VALIDATION_ERROR", "NOT_FOUND", "UPSTREAM_UNAVAILABLE", "INTERNAL_ERROR"]
ToolName = Literal["predict_churn", "predict_fraud", "predict_qoe", "fetch_customer_data"]
ScoringStatus = Literal["pending", "processing", "completed", "failed"]
ChatRole = Literal["user", "assistant", "tool"]


class Error(BaseModel):
    """Structured error envelope returned by every failing endpoint."""

    model_config = ConfigDict(
        json_schema_extra={
            # The contract's description, byte-exact (a docstring cannot carry
            # this single 111-character line under the line-length limit).
            "description": (
                "Structured error envelope returned by every failing endpoint. "
                "Never contains tracebacks or internal details."
            )
        }
    )

    code: ErrorStatusCode = Field(
        description="Stable machine-readable error code (see contracts/errors.md)."
    )
    message: str = Field(
        description=(
            "Human-readable summary; for INTERNAL_ERROR a fixed generic message with the "
            "traceback logged server-side only."
        )
    )
    details: list[ErrorDetail] | None = Field(
        description=(
            "Optional structured details (validation field errors or the failing upstream "
            "check); null when not applicable."
        )
    )


class ErrorDetail(BaseModel):
    """One structured detail entry (a failing field or upstream check)."""

    field: str = Field(description="Field name or dependency name the detail refers to.")
    message: str = Field(description="What failed.")


class HealthCheck(BaseModel):
    """One bounded dependency check result."""

    name: Literal["database", "ogx"] = Field(description="Dependency name.")
    status: Literal["ok"] = Field(description="Always ok on 200.")


class HealthStatus(BaseModel):
    """Readiness result; returned only when every check passed."""

    status: Literal["ok"] = Field(
        description=(
            "Always ok on 200; any failing check yields 503 with the Error envelope instead."
        )
    )
    checks: list[HealthCheck] = Field(description="One entry per dependency check (database, ogx).")


class RegionQoe(BaseModel):
    """Average QoE for one region over a completed run's QoE predictions."""

    region: str = Field(description="Region name assigned by the data generator.")
    avg_qoe: float = Field(description="Mean QoE score over the region's scored customers.")
    customers_scored: int = Field(description="Number of the region's customers scored for QoE.")


class MetricsSummary(BaseModel):
    """Dashboard summary metrics computed SQL-side from the latest completed run."""

    model_config = ConfigDict(
        json_schema_extra={
            # The contract's description, byte-exact (its trailing newline is
            # unreachable through a docstring, which pydantic strips).
            "description": (
                "Dashboard summary metrics computed SQL-side from the latest completed\n"
                "scoring run. Every field is null when no completed run exists\n"
                "(run_id null); the shape never changes between those two states.\n"
            )
        }
    )

    run_id: UUID | None = Field(
        description="The completed run these metrics were computed from, or null."
    )
    generated_at: datetime = Field(description="When the summary was computed.")
    customers_scored: int | None = Field(
        description="Customers scored for churn and QoE in the run."
    )
    transactions_scored: int | None = Field(description="Transactions scored for fraud in the run.")
    overall_churn_rate: Annotated[float | None, Field(ge=0.0, le=1.0)] = Field(
        description="Share of scored customers predicted Will Churn."
    )
    fraud_count: int | None = Field(description="Count of transactions predicted Fraud in the run.")
    avg_qoe_by_region: list[RegionQoe] | None = Field(
        description=(
            "Average QoE per region over the run's QoE predictions, ordered by "
            "region name ascending."
        )
    )
    worst_region: str | None = Field(
        description="Region with the lowest average QoE (ties broken by region name ascending)."
    )
    revenue_at_risk: float | None = Field(
        description="Sum of dollar_weight over customers predicted Will Churn."
    )
    total_revenue_scored: float | None = Field(
        description="Sum of dollar_weight over all scored customers."
    )


class ScoringRunCreated(BaseModel):
    """Response of the scoring-run trigger; the run_id is the poll handle."""

    run_id: UUID = Field(
        description="Machine-readable identifier for polling GET /api/v1/scoring/runs/{run_id}."
    )
    status: Literal["pending"] = Field(description="Always pending at creation.")
    created_at: datetime = Field(description="When the run was enqueued.")


class ScoringRunSummary(BaseModel):
    """List entry for a scoring run."""

    run_id: UUID = Field(description="Scoring run identifier.")
    status: ScoringStatus = Field(description="Run lifecycle state.")
    created_at: datetime = Field(description="When the run was enqueued.")
    finished_at: datetime | None = Field(
        description="When the run reached completed or failed; null while pending/processing."
    )


class ScoringRunDetail(BaseModel):
    """Status and progress of one scoring run (customer-grain progress counters)."""

    model_config = ConfigDict(
        json_schema_extra={
            # The contract's description, byte-exact (a single long line).
            "description": (
                "Status and progress of one scoring run. Progress counters are "
                "customer-grain (the scoring batch unit); fraud transactions are "
                "processed within each customer batch."
            )
        }
    )

    run_id: UUID = Field(description="Scoring run identifier.")
    status: ScoringStatus = Field(
        description=(
            "Run lifecycle state; a run interrupted by a backend restart remains queryable "
            "in its last persisted state (v1 does not resume it - re-trigger starts a new run)."
        )
    )
    created_at: datetime = Field(description="When the run was enqueued.")
    started_at: datetime | None = Field(
        description="When the worker picked the run up; null while pending."
    )
    finished_at: datetime | None = Field(
        description="When the run reached completed or failed; null while pending/processing."
    )
    total_customers: int = Field(
        description="Customers to score in this run (set once counting completes)."
    )
    processed_customers: int = Field(
        description="Customers whose churn/QoE (and whose transactions' fraud) scoring finished."
    )
    failed_customers: int = Field(
        description=(
            "Customers whose scoring produced per-record errors (isolated; the run continues)."
        )
    )
    error: str | None = Field(
        description="Run-level failure message when status is failed; null otherwise."
    )


class ChatSession(BaseModel):
    """One chat session."""

    session_id: UUID = Field(description="Session identifier.")
    title: str | None = Field(
        description=(
            "Server-derived from the first user message (first 80 characters); "
            "null until the first turn."
        )
    )
    created_at: datetime = Field(description="When the session was created.")
    updated_at: datetime = Field(description="When the session last received a message.")


class ChatMessage(BaseModel):
    """One persisted chat message (user, assistant, or tool result)."""

    message_id: UUID = Field(
        description="Message identifier (server-assigned; writes are idempotent per message id)."
    )
    session_id: UUID = Field(description="Owning session identifier.")
    position: Annotated[int, Field(ge=1)] = Field(
        description="1-based append position within the session; messages return ordered by it."
    )
    role: ChatRole = Field(description="Message role; tool entries carry tool_name.")
    content: str = Field(
        description="Message content (for role tool, the compact tool result JSON)."
    )
    tool_name: str | None = Field(
        description="Tool name for role tool messages; null for user/assistant."
    )
    created_at: datetime = Field(description="When the message was appended.")


class ChatSessionDetail(BaseModel):
    """A chat session with its messages in append order."""

    session: ChatSession
    messages: list[ChatMessage] = Field(
        description=(
            "All messages in append order (position ascending), including role tool entries."
        )
    )


class ChatTurnRequest(BaseModel):
    """One user chat turn."""

    content: Annotated[str, Field(min_length=1, max_length=8000)] = Field(
        description="The analyst's message."
    )


class ToolEvent(BaseModel):
    """One executed agent tool call in the persisted transcript and the turn response."""

    tool_name: ToolName = Field(
        description="The executed tool (exactly four tools are registered)."
    )
    arguments: dict[str, Any] = Field(description="The validated tool arguments as executed.")
    status: Literal["ok", "error"] = Field(
        description="Tool execution outcome; failures become data, never exceptions."
    )
    duration_ms: Annotated[int, Field(ge=0)] = Field(
        description="Wall-clock execution time in milliseconds."
    )
    error: str | None = Field(description="Error summary when status is error; null otherwise.")
    result: dict[str, Any] | None = Field(
        description=(
            "Compact tool result; for fetch_customer_data the lightweight reference (result_id, "
            "row count, truncation marker), for predictions small domain payloads."
        )
    )


class TokenUsage(BaseModel):
    """Token accounting accumulated across the turn's LLM round trips."""

    prompt_tokens: int = Field(description="Sum of prompt tokens over the turn's LLM calls.")
    completion_tokens: int = Field(
        description="Sum of completion tokens over the turn's LLM calls."
    )
    total_tokens: int = Field(description="prompt_tokens plus completion_tokens.")
    llm_calls: int = Field(description="Number of LLM round trips the turn used.")


class ChatTurnResponse(BaseModel):
    """Result of one synchronous agent turn."""

    session_id: UUID = Field(description="The session the turn ran in.")
    user_message_id: UUID = Field(description="The persisted user message of this turn.")
    assistant_message_id: UUID = Field(
        description="The persisted final assistant message of this turn."
    )
    answer: str = Field(
        description=(
            "The final assistant answer, or the graceful partial answer when truncated is true."
        )
    )
    truncated: bool = Field(
        description=(
            "True when the server-side turn deadline expired and the loop stopped early "
            "(never an error - the response is 200)."
        )
    )
    tool_events: list[ToolEvent] = Field(
        description=(
            "The turn's tool history in execution order; bulky results appear as the compact "
            "fetch_customer_data reference, never raw row sets."
        )
    )
    usage: TokenUsage
    created_at: datetime = Field(description="When the turn completed.")
