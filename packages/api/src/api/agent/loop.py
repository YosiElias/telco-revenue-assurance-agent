"""The bounded agent tool-calling loop (``contracts/ogx-agent-api.md`` §3-6).

One turn: send the message list plus the four tool definitions, execute every
returned tool call in-process at the registry's single execution point,
append each ``role: tool`` result, and re-invoke until the model answers
without tool calls. The loop is bounded four ways — ``AGENT_MAX_ITERATIONS``
LLM round trips, a same-tool loop detector breaking after 5 consecutive
iterations calling one tool, a one-shot ``tool_choice=required`` nudge when
the model answers without calling tools (with plain-text tool-call
detection), and the server-side turn deadline that stops the loop and
returns a graceful partial answer marked truncated. Tool failures become
``role: tool`` error results the model can recover from; the turn never
dies on a malformed call.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, cast

from api.agent.context import window_history, wire_tool_call
from api.agent.llm_client import CompletionToolCall, CompletionUsage, LLMBackend
from api.agent.tools import JsonObject, ToolRegistry, ToolStatus
from api.schemas import JsonValue, ToolName

#: The same-tool loop detector bound (consecutive iterations calling one tool).
SAME_TOOL_REPEAT_LIMIT = 5

StopReason = Literal["final", "iteration_cap", "same_tool_loop", "deadline"]

SYSTEM_PROMPT = (
    "You are a telco revenue assurance analyst assistant. Answer analyst questions about "
    "customers, churn risk, fraud and quality of experience using the four provided tools: "
    "predict_churn, predict_fraud, predict_qoe and fetch_customer_data. Always ground answers "
    "in tool results; never invent customer data. Bulky fetch results arrive as a compact "
    "reference with a preview - summarize from the preview and re-run the tool with narrower "
    "filters when you need more rows. When calling tools, array parameters take JSON arrays "
    "(never a bare string), and parameters you do not need must be omitted entirely - never "
    "pass the string 'null'."
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class TokenTotals:
    """Token accounting accumulated across the turn's LLM round trips."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    llm_calls: int = 0

    def add(self, usage: CompletionUsage) -> None:
        """Accumulate one round trip's usage."""
        self.prompt_tokens += usage.prompt_tokens
        self.completion_tokens += usage.completion_tokens
        self.total_tokens += usage.total_tokens
        self.llm_calls += 1


@dataclass(frozen=True)
class ToolEventRecord:
    """One executed tool call in the turn's tool history."""

    # Unknown tools are never recorded (the api-http ToolEvent enum holds
    # the four registered tools only), so the name is always a ToolName.
    tool_name: ToolName
    arguments: dict[str, JsonValue]
    status: ToolStatus
    duration_ms: int
    error: str | None
    result: JsonObject | None


@dataclass
class TurnResult:
    """Everything the chat route needs from one agent turn."""

    answer: str
    truncated: bool
    stop_reason: StopReason
    tool_events: list[ToolEventRecord] = field(default_factory=list)
    usage: TokenTotals = field(default_factory=TokenTotals)
    turn_messages: list[dict[str, JsonValue]] = field(default_factory=list)


@dataclass
class _LoopState:
    """Mutable bookkeeping for one turn."""

    nudged: bool = False
    nudge_pending: bool = False
    repeat_tool: str | None = None
    repeat_count: int = 0


async def run_agent_turn(
    *,
    llm: LLMBackend,
    tools: ToolRegistry,
    history: Sequence[dict[str, JsonValue]],
    user_content: str,
    max_iterations: int,
    turn_deadline_seconds: float,
    system_prompt: str = SYSTEM_PROMPT,
    on_tool_result: Callable[[ToolEventRecord], Awaitable[None]] | None = None,
) -> TurnResult:
    """Run one bounded agent turn and return its answer plus tool history."""
    result = TurnResult(answer="", truncated=False, stop_reason="final")
    messages: list[dict[str, JsonValue]] = [
        {"role": "system", "content": system_prompt},
        *window_history(list(history)),
        {"role": "user", "content": user_content},
    ]
    result.turn_messages.append(messages[-1])
    state = _LoopState()
    deadline = time.monotonic() + turn_deadline_seconds
    iterations = 0
    while True:
        if iterations >= max_iterations:
            return _stop_at_iteration_cap(result, messages, max_iterations)
        response = await llm.complete(
            messages,
            tools=tools.openai_tools(),
            tool_choice="required" if state.nudge_pending else "auto",
        )
        state.nudge_pending = False
        result.usage.add(response.usage)
        iterations += 1
        calls = response.message.tool_calls
        if not calls:
            outcome = _handle_no_tool_response(
                result,
                messages,
                state,
                tools,
                response.message.content or "",
                deadline,
                turn_deadline_seconds,
            )
            if outcome is not None:
                return outcome
            continue
        if time.monotonic() >= deadline:
            return _stop_at_deadline(result, messages, turn_deadline_seconds)
        _append_assistant_calls(messages, result.turn_messages, calls)
        await _execute_calls(result, messages, state, tools, calls, on_tool_result)
        if state.repeat_count >= SAME_TOOL_REPEAT_LIMIT:
            return _stop_at_same_tool(result, messages, state)
        if time.monotonic() >= deadline:
            return _stop_at_deadline(result, messages, turn_deadline_seconds)


def _handle_no_tool_response(
    result: TurnResult,
    messages: list[dict[str, JsonValue]],
    state: _LoopState,
    tools: ToolRegistry,
    content: str,
    deadline: float,
    turn_deadline_seconds: float,
) -> TurnResult | None:
    """Handle a no-tool-call response: nudge once, else accept as the answer.

    The one-shot ``tool_choice=required`` nudge fires when the response looks
    like a tool call written as plain text (the model naming a registered
    tool without using the tool-calling interface); the corrective hint rides
    along on the wire only — it is not part of the persisted transcript.
    Returns None when the loop should re-invoke with the nudge.
    """
    if not state.nudged and _mentions_registered_tool(content, tools):
        if time.monotonic() >= deadline:
            return _stop_at_deadline(result, messages, turn_deadline_seconds)
        state.nudged = True
        state.nudge_pending = True
        messages.append({"role": "assistant", "content": content})
        result.turn_messages.append(messages[-1])
        messages.append(
            {
                "role": "user",
                "content": (
                    "You described a tool call as text. Call the tool through the "
                    "tool-calling interface instead."
                ),
            }
        )
        return None
    result.stop_reason = "final"
    result.answer = content
    _append_assistant_answer(messages, result.turn_messages, content)
    return result


def _append_assistant_calls(
    messages: list[dict[str, JsonValue]],
    turn_messages: list[dict[str, JsonValue]],
    calls: Sequence[CompletionToolCall],
) -> None:
    """Append the assistant ``tool_calls`` message (wire and transcript)."""
    message: dict[str, JsonValue] = {
        "role": "assistant",
        "content": None,
        "tool_calls": [wire_tool_call(call.id, call.name, call.arguments) for call in calls],
    }
    messages.append(message)
    turn_messages.append(message)


async def _execute_calls(
    result: TurnResult,
    messages: list[dict[str, JsonValue]],
    state: _LoopState,
    tools: ToolRegistry,
    calls: Sequence[CompletionToolCall],
    on_tool_result: Callable[[ToolEventRecord], Awaitable[None]] | None,
) -> None:
    """Execute each tool call in order and append its ``role: tool`` result."""
    _track_same_tool(state, [call.name for call in calls])
    for call in calls:
        execution = await tools.execute(call.name, call.arguments)
        if tools.is_registered(call.name):
            event = ToolEventRecord(
                tool_name=cast(ToolName, execution.tool_name),
                arguments=execution.arguments,
                status=execution.status,
                duration_ms=execution.duration_ms,
                error=execution.error,
                result=execution.result,
            )
            result.tool_events.append(event)
            if on_tool_result is not None:
                await on_tool_result(event)
        message: dict[str, JsonValue] = {
            "role": "tool",
            "tool_call_id": call.id,
            "name": call.name,
            "content": execution.llm_content,
        }
        messages.append(message)
        result.turn_messages.append(message)


def _track_same_tool(state: _LoopState, names: Sequence[str]) -> None:
    """Update the same-tool loop detector for one iteration's calls."""
    unique = set(names)
    if len(unique) != 1:
        state.repeat_tool = None
        state.repeat_count = 0
    elif state.repeat_tool == names[0]:
        state.repeat_count += 1
    else:
        state.repeat_tool = names[0]
        state.repeat_count = 1


def _mentions_registered_tool(content: str, tools: ToolRegistry) -> bool:
    """Plain-text tool-call detection: the text names a registered tool."""
    return any(re.search(rf"\b{re.escape(name)}\b", content) for name in _registered_names(tools))


def _registered_names(tools: ToolRegistry) -> tuple[str, ...]:
    """Return the four registered tool names (in registration order)."""
    return tools.registered_names()


def _append_assistant_answer(
    messages: list[dict[str, JsonValue]], turn_messages: list[dict[str, JsonValue]], answer: str
) -> None:
    """Append the final assistant answer message (wire and transcript)."""
    message: dict[str, JsonValue] = {"role": "assistant", "content": answer}
    messages.append(message)
    turn_messages.append(message)


def _stop_at_iteration_cap(
    result: TurnResult, messages: list[dict[str, JsonValue]], max_iterations: int
) -> TurnResult:
    """Graceful stop at the iteration bound (the event carries the count)."""
    _LOGGER.error(
        "agent turn exceeded the iteration cap",
        extra={"max_iterations": max_iterations, "tool_events": len(result.tool_events)},
    )
    result.stop_reason = "iteration_cap"
    result.answer = (
        f"I stopped after {max_iterations} reasoning steps without reaching a final answer "
        "(the per-turn iteration limit). Please narrow the question or start a new turn."
    )
    _append_assistant_answer(messages, result.turn_messages, result.answer)
    return result


def _stop_at_same_tool(
    result: TurnResult, messages: list[dict[str, JsonValue]], state: _LoopState
) -> TurnResult:
    """Graceful stop from the same-tool loop detector."""
    _LOGGER.error(
        "agent turn hit the same-tool loop detector",
        extra={"tool": state.repeat_tool, "repeat_count": state.repeat_count},
    )
    result.stop_reason = "same_tool_loop"
    result.answer = (
        f"I stopped after calling {state.repeat_tool} {state.repeat_count} times in a row "
        "without making progress. Please rephrase the question or narrow the request."
    )
    _append_assistant_answer(messages, result.turn_messages, result.answer)
    return result


def _stop_at_deadline(
    result: TurnResult, messages: list[dict[str, JsonValue]], turn_deadline_seconds: float
) -> TurnResult:
    """Graceful partial answer at the turn deadline, marked truncated."""
    _LOGGER.warning(
        "agent turn hit the server-side deadline",
        extra={
            "turn_deadline_seconds": turn_deadline_seconds,
            "tool_events": len(result.tool_events),
        },
    )
    result.stop_reason = "deadline"
    result.truncated = True
    result.answer = _partial_answer(result, turn_deadline_seconds)
    _append_assistant_answer(messages, result.turn_messages, result.answer)
    return result


def _partial_answer(result: TurnResult, turn_deadline_seconds: float) -> str:
    """Build a graceful partial answer from the conversation so far."""
    for message in reversed(result.turn_messages):
        if message.get("role") == "assistant" and message.get("content"):
            content = str(message["content"])
            return f"[Turn deadline reached] {content}"
    names: list[str] = []
    for event in result.tool_events:
        if event.tool_name not in names:
            names.append(event.tool_name)
    used = ", ".join(names) if names else "none"
    return (
        f"[Turn deadline reached after {turn_deadline_seconds:.0f}s] I could not complete the "
        f"analysis in time. Tools used so far: {used}. Please ask again to retry."
    )
