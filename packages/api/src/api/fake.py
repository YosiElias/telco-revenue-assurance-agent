"""In-memory fake API components for downstream consumers (the frontend).

``create_fake_app`` builds the real application with every dependency
doubled: the shipped ``InMemoryDataService`` and ``FakePredictionTools`` from
the sibling packages, a scripted LLM backend speaking the agent-loop
protocol, and a static healthy OGX probe. It needs no environment variables
and no live dependency, so frontend contract tests can drive the full route
map (same OpenAPI document, same envelope, same behaviors) in-process —
``fastapi.testclient.TestClient(create_fake_app())``.
"""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import FastAPI

from api.agent.llm_client import (
    CompletionMessage,
    CompletionResponse,
    CompletionToolCall,
    CompletionUsage,
    LLMBackend,
    OGXHealthProbe,
    WireMessage,
    WireTool,
)
from api.config import ApiSettings
from api.main import create_app
from api.schemas import JsonValue
from data import InMemoryDataService
from predictions import FakePredictionTools

#: The canned turn the fake backend serves by default: one bounded fetch
#: tool call, then a final answer (deterministic, no environment needed).
DEFAULT_FAKE_SCRIPT: tuple[CompletionResponse, ...] = (
    CompletionResponse(
        message=CompletionMessage(
            content=None,
            tool_calls=[
                CompletionToolCall(
                    id="call_fake_fetch",
                    name="fetch_customer_data",
                    arguments='{"customer_ids": ["CUST-FAKE-1"]}',
                )
            ],
        ),
        usage=CompletionUsage(prompt_tokens=48, completion_tokens=12, total_tokens=60),
    ),
    CompletionResponse(
        message=CompletionMessage(
            content="The store holds no matching customers for this query in the fake backend.",
            tool_calls=[],
        ),
        usage=CompletionUsage(prompt_tokens=96, completion_tokens=24, total_tokens=120),
    ),
)


class FakeLLMBackend:
    """A scripted ``LLMBackend``: serves the script, holding the last response."""

    def __init__(self, script: Sequence[CompletionResponse] = DEFAULT_FAKE_SCRIPT) -> None:
        """Capture the response script (the last entry repeats)."""
        self._script = list(script)
        self._position = 0
        self.requests: list[dict[str, JsonValue]] = []

    async def complete(
        self,
        messages: Sequence[WireMessage],
        *,
        tools: Sequence[WireTool],
        tool_choice: str,
    ) -> CompletionResponse:
        """Serve the next scripted response and record the request."""
        self.requests.append(
            {
                "tool_choice": tool_choice,
                "messages": [dict(message) for message in messages],
                "tool_count": len(tools),
            }
        )
        response = self._script[min(self._position, len(self._script) - 1)]
        self._position += 1
        return response


class StaticOGXProbe:
    """A static OGX health probe (the fake backend is always healthy)."""

    def __init__(self, healthy: bool = True) -> None:
        """Capture the fixed health answer."""
        self._healthy = healthy

    async def check(self) -> bool:
        """Return the fixed answer."""
        return self._healthy

    async def aclose(self) -> None:
        """Nothing to release."""


def fake_settings() -> ApiSettings:
    """Environment-free settings for the fake app."""
    return ApiSettings(ogx_base_url="http://ogx-fake.invalid/v1", ogx_api_key="fake")


def create_fake_app(
    *,
    service: InMemoryDataService | None = None,
    llm: LLMBackend | None = None,
    ogx_probe: OGXHealthProbe | None = None,
) -> FastAPI:
    """Build the full API over in-memory doubles; no environment, no dependency."""
    from api.state import fake_service_factory

    resolved_service = service if service is not None else InMemoryDataService()
    resolved_llm = llm if llm is not None else FakeLLMBackend()
    resolved_probe = ogx_probe if ogx_probe is not None else StaticOGXProbe()
    return create_app(
        settings=fake_settings(),
        llm_client=resolved_llm,
        prediction_tools=FakePredictionTools(),
        service_factory=fake_service_factory(resolved_service),
        ogx_probe=resolved_probe,
    )
