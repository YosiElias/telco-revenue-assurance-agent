"""Synchronous OGX Responses adapter with durable logical-session history."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from api.db.session import ApiSettings
from common.errors import ErrorCode, UpstreamError
from common.http import HttpClient

OGX_DEADLINE_SECONDS = 110.0
OGX_SESSION_METADATA_KEY = "telco_session_id"
OGX_CHAT_INSTRUCTIONS = (
    "You are the Telco Revenue Assurance analyst assistant. For questions about customer, "
    "billing, transaction, churn, fraud, or QoE data, use the available tools and base factual "
    "answers only on their results. For questions about a selected scoring run, start by using "
    "fetch_customer_data to retrieve persisted prediction rows and relevant customer, region, "
    "dollar-weight, or transaction records. Each data-fetch page is limited to 100 records; use "
    "bounded pages and state the scope when the available results are partial. Use those "
    "run-scoped rows to choose relevant IDs, then call predict_churn and predict_qoe for relevant "
    "customer IDs and predict_fraud for relevant transaction IDs. Prediction tools accept at most "
    "100 IDs per call; use bounded batches and only IDs returned by the data-fetch tool. Do not "
    "claim full-run counts, rates, "
    "or rankings from a partial page or sample. State the scope and missing evidence. Calculate "
    "comparisons only from returned records. Keep fraud transaction counts separate from distinct "
    "customer counts, join fraud to churn by customer ID, and use a customer's dollar_weight once "
    "in customer rankings. Treat associations in synthetic data as associations, not proven "
    "causes. Interpret churn classes only when a verified class map is available; otherwise report "
    "raw class IDs and say the mapping is unverified. Do not invent probabilities or confidence "
    "values. Actually call tools rather than listing example calls or asking the user "
    "to make them. "
    "If a tool fails or cannot cover the request within its bounds, describe the limitation and do "
    "not present unsupported conclusions. You may recommend review or outreach, but cannot block "
    "accounts or send offers. For general questions unrelated to this data, answer normally."
)
_TOOL_NAMES_BY_SERVER = {
    "prediction-tools": frozenset({"predict_churn", "predict_fraud", "predict_qoe"}),
    "data-fetch-tool": frozenset({"fetch_customer_data"}),
}
_MAX_LOGGED_TOOL_CALLS = 32


class OgxRequestRejected(UpstreamError):
    """OGX returned an explicit status that rejects the request before acceptance."""


@dataclass(frozen=True, slots=True)
class OgxToolCall:
    """Sanitized tool-call metadata safe to include in application logs."""

    server_label: str
    name: str
    status: str


@dataclass(frozen=True, slots=True)
class OgxReply:
    response_id: str
    conversation_id: str | None
    text: str
    tool_calls: tuple[OgxToolCall, ...] = ()
    tool_call_count: int | None = None


class OgxResponsesClient:
    """Send one bounded, non-streaming request to the configured OGX endpoint."""

    def __init__(
        self,
        settings: ApiSettings,
        http_client: HttpClient | None = None,
    ) -> None:
        self._url = f"{str(settings.ogx_base_url).rstrip('/')}/v1/responses"
        self._model_id = settings.ogx_model_id
        self._tools = [
            {
                "type": "mcp",
                "server_label": "prediction-tools",
                "server_url": str(settings.prediction_mcp_url),
            },
            {
                "type": "mcp",
                "server_label": "data-fetch-tool",
                "server_url": str(settings.data_fetch_mcp_url),
            },
        ]
        self._http = http_client or HttpClient(timeout_seconds=OGX_DEADLINE_SECONDS)
        self._owns_http = http_client is None

    async def create_response(
        self,
        session_id: UUID,
        message: str,
        *,
        previous_response_id: str | None = None,
        selected_run_id: UUID | None = None,
    ) -> OgxReply:
        payload: dict[str, object] = {
            "model": self._model_id,
            "input": message,
            "instructions": _request_instructions(selected_run_id),
            "metadata": {OGX_SESSION_METADATA_KEY: str(session_id)},
            "store": True,
            "stream": False,
            "tools": self._tools,
            "tool_choice": "auto",
        }
        if previous_response_id is not None:
            payload["previous_response_id"] = previous_response_id
        try:
            response = await self._http.request(
                "POST",
                self._url,
                json=payload,
                retryable=False,
                timeout_seconds=OGX_DEADLINE_SECONDS,
            )
        except Exception as exc:
            raise UpstreamError(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "The analyst assistant is temporarily unavailable.",
                retryable=True,
            ) from exc

        if response.status_code >= 400:
            error_type = (
                OgxRequestRejected
                if response.status_code in {400, 401, 403, 429}
                else UpstreamError
            )
            raise error_type(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "The analyst assistant could not complete the request.",
                retryable=response.status_code in {429, 500, 502, 503, 504},
            )
        try:
            body = response.json()
            return _parse_reply(body, str(session_id), previous_response_id)
        except (TypeError, ValueError, KeyError) as exc:
            raise UpstreamError(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "The analyst assistant returned an invalid response.",
                retryable=False,
            ) from exc

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()


def _parse_reply(
    body: object, expected_session: str, expected_previous_response_id: str | None
) -> OgxReply:
    if not isinstance(body, Mapping):
        raise ValueError("OGX response must be an object.")
    response_id = body.get("id")
    response_object = body.get("object", "response")
    status = body.get("status")
    created_at = body.get("created_at")
    model = body.get("model")
    conversation_id = body.get("conversation")
    metadata = body.get("metadata")
    output = body.get("output")
    if not isinstance(response_id, str) or not response_id:
        raise ValueError("OGX response id is missing.")
    if response_object != "response":
        raise ValueError("OGX response object discriminator is invalid.")
    if status != "completed":
        raise ValueError("OGX response is not completed.")
    if isinstance(created_at, bool) or not isinstance(created_at, int) or created_at < 0:
        raise ValueError("OGX response creation timestamp is invalid.")
    if not isinstance(model, str):
        raise ValueError("OGX response model is missing.")
    if conversation_id is not None and not isinstance(conversation_id, str):
        raise ValueError("OGX response conversation is invalid.")
    if (
        not isinstance(metadata, Mapping)
        or metadata.get(OGX_SESSION_METADATA_KEY) != expected_session
    ):
        raise ValueError("OGX response session metadata does not match.")
    if body.get("previous_response_id") != expected_previous_response_id:
        raise ValueError("OGX response history does not match.")
    if body.get("store") is not True:
        raise ValueError("OGX response was not stored.")
    if not isinstance(output, list) or not output:
        raise ValueError("OGX response output is missing.")

    text_blocks: list[str] = []
    tool_calls: list[OgxToolCall] = []
    tool_call_count = 0
    for item in output:
        if not isinstance(item, Mapping):
            continue
        if item.get("type") in {"mcp_call", "mcp_approval_request"}:
            tool_call_count += 1
            if len(tool_calls) < _MAX_LOGGED_TOOL_CALLS:
                trace = _parse_tool_call(item)
                if trace is not None:
                    tool_calls.append(trace)
            continue
        if item.get("type") != "message":
            continue
        if not isinstance(item.get("id"), str):
            raise ValueError("OGX assistant message id is missing.")
        if item.get("role") != "assistant" or item.get("status") != "completed":
            raise ValueError("OGX assistant message is not completed.")
        content = item.get("content")
        if not isinstance(content, list) or not content:
            raise ValueError("OGX assistant message content is missing.")
        for block in content:
            if (
                not isinstance(block, Mapping)
                or block.get("type") != "output_text"
                or not isinstance(block.get("text"), str)
            ):
                raise ValueError("OGX assistant message contains invalid output text.")
            text_blocks.append(block["text"])
    text = "\n".join(text_blocks).strip()
    if not text:
        raise ValueError("OGX returned no completed assistant text.")
    return OgxReply(
        response_id=response_id,
        conversation_id=conversation_id,
        text=text,
        tool_calls=tuple(tool_calls),
        tool_call_count=tool_call_count,
    )


def _request_instructions(selected_run_id: UUID | None) -> str:
    if selected_run_id is None:
        run_context = (
            "Current selected scoring run ID: none. Do not infer a run from conversation history "
            "or choose the latest run; ask the analyst to select a run before answering a "
            "run-specific question."
        )
    else:
        run_context = (
            f"Current selected scoring run ID for this message: {selected_run_id}. Use this exact "
            "ID for every persisted prediction query. It overrides any earlier run selection in "
            "the conversation. Do not substitute another run."
        )
    return f"{OGX_CHAT_INSTRUCTIONS}\n\n{run_context}"


def _parse_tool_call(item: Mapping[str, object]) -> OgxToolCall | None:
    server_label = item.get("server_label")
    name = item.get("name")
    if not isinstance(server_label, str) or not isinstance(name, str):
        return None
    allowed_names = _TOOL_NAMES_BY_SERVER.get(server_label)
    if allowed_names is None or name not in allowed_names:
        return OgxToolCall(server_label="unknown", name="unknown", status="unrecognized")

    if item.get("type") == "mcp_approval_request" or item.get("approval_request_id"):
        status = "approval_required"
    elif item.get("error") is not None or item.get("status") == "failed":
        status = "failed"
    elif item.get("status") == "completed" or "output" in item:
        status = "completed"
    else:
        status = "unknown"
    return OgxToolCall(server_label=server_label, name=name, status=status)
