"""Context-window management for the agent loop (``contracts/ogx-agent-api.md`` §4).

Three concerns: per-tool-result truncation with the explicit marker, history
windowing that only ever drops an assistant ``tool_calls`` message together
with all of its tool results (one atomic group — dropping a tool result alone
orphans the pair), and rebuilding the wire-format message list from the
persisted chat transcript (whose storage shape is display-grain and carries
no tool-call ids).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from api.agent.llm_client import WireMessage
from api.schemas import JsonValue
from data import ChatMessageRecord, ChatMessageWrite

#: The exact truncation marker from the frozen contracts.
TRUNCATION_MARKER = "[Result truncated due to size]"

#: How many history messages the loop sends to OGX (groups kept atomic).
MAX_HISTORY_MESSAGES = 24


def truncate_result(content: str, *, max_chars: int) -> str:
    """Cap a tool result at ``max_chars`` with the explicit truncation marker."""
    if len(content) <= max_chars:
        return content
    return f"{content[:max_chars]}\n{TRUNCATION_MARKER}"


def group_message_units(messages: Sequence[WireMessage]) -> list[list[WireMessage]]:
    """Split messages into units; tool results stay glued to their carrier.

    A unit is one message, except that an assistant ``tool_calls`` message and
    every immediately following ``role: tool`` result form a single unit —
    the atomic grouping windowing must preserve.
    """
    units: list[list[WireMessage]] = []
    current: list[WireMessage] = []
    for message in messages:
        if _belongs_to_open_unit(current, message):
            current.append(message)
            continue
        if current:
            units.append(current)
        current = [message]
    if current:
        units.append(current)
    return units


def _belongs_to_open_unit(current: list[WireMessage], message: WireMessage) -> bool:
    """Return True when ``message`` is a tool result of the open carrier."""
    if message.get("role") != "tool" or not current:
        return False
    carrier = current[0]
    return carrier.get("role") == "assistant" and bool(carrier.get("tool_calls"))


def window_history(
    messages: Sequence[WireMessage], *, max_messages: int = MAX_HISTORY_MESSAGES
) -> list[WireMessage]:
    """Keep the most recent messages, whole atomic groups only."""
    kept: list[list[WireMessage]] = []
    total = 0
    for unit in reversed(group_message_units(messages)):
        if kept and total + len(unit) > max_messages:
            break
        kept.append(unit)
        total += len(unit)
    kept.reverse()
    return [message for unit in kept for message in unit]


def rebuild_llm_messages(records: Sequence[ChatMessageRecord]) -> list[WireMessage]:
    """Rebuild the wire-format history from persisted chat messages.

    The persisted transcript stores tool results with their tool name but no
    tool-call ids or arguments, and their carrier assistant message as an
    empty-content row. Each run of tool messages therefore gets a synthesized
    carrier: an assistant ``tool_calls`` message whose call ids derive from
    the tool messages' message ids (deterministic, unique) and whose
    arguments are empty objects. The structure — carrier followed by its
    results — is what the ordering guarantee requires.
    """
    messages: list[WireMessage] = []
    index = 0
    while index < len(records):
        record = records[index]
        if record.role == "assistant" and record.content == "" and _next_is_tool(records, index):
            # The persisted carrier row; re-synthesized from its tool results.
            index += 1
            continue
        if record.role != "tool":
            messages.append({"role": record.role, "content": record.content})
            index += 1
            continue
        run: list[ChatMessageRecord] = []
        while index < len(records) and records[index].role == "tool":
            run.append(records[index])
            index += 1
        messages.extend(_synthesized_group(run))
    return messages


def _next_is_tool(records: Sequence[ChatMessageRecord], index: int) -> bool:
    """Return True when the record after ``index`` is a tool message."""
    following = index + 1
    return following < len(records) and records[following].role == "tool"


def _synthesized_group(run: Sequence[ChatMessageRecord]) -> list[WireMessage]:
    """Build a carrier assistant tool_calls message plus its tool results."""
    group: list[WireMessage] = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": _call_id(record),
                    "type": "function",
                    "function": {"name": record.tool_name or "unknown", "arguments": "{}"},
                }
                for record in run
            ],
        }
    ]
    for record in run:
        group.append(
            {
                "role": "tool",
                "tool_call_id": _call_id(record),
                "name": record.tool_name or "unknown",
                "content": record.content,
            }
        )
    return group


def _call_id(record: ChatMessageRecord) -> str:
    """Return the deterministic tool-call id for one persisted tool message."""
    return f"call_{record.message_id}"


def messages_to_writes(messages: Sequence[WireMessage]) -> list[ChatMessageWrite]:
    """Map loop wire messages to the append-only persistence writes.

    Assistant ``tool_calls`` carriers persist with empty content (the compact
    tool results follow as ``role: tool`` messages); the turn's final
    assistant message carries the answer.
    """
    writes: list[ChatMessageWrite] = []
    for message in messages:
        role = cast("str", message["role"])
        if role == "assistant":
            writes.append(
                ChatMessageWrite(
                    role="assistant", content=cast("str", message.get("content") or "")
                )
            )
        elif role == "tool":
            writes.append(
                ChatMessageWrite(
                    role="tool",
                    content=cast("str", message.get("content")),
                    tool_name=cast("str", message.get("name")),
                )
            )
        else:
            writes.append(
                ChatMessageWrite(role="user", content=cast("str", message.get("content")))
            )
    return writes


def wire_tool_call(call_id: str, name: str, arguments: str) -> dict[str, JsonValue]:
    """Return the OpenAI wire shape of one assistant tool call."""
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }
