"""The OGX chat-completions client (``contracts/ogx-agent-api.md``).

The backend's OpenAI SDK client points at OGX — never directly at vLLM. The
base URL always ends at ``/v1`` (normalized in ``ApiSettings``), the SDK's
own retries are disabled (``max_retries=0`` — no in-loop retries; a failed
call fails the turn loudly), and model-id candidates are resolved by
retrying only on 404/not-found, caching the working id in-process.

The agent loop depends on the small :class:`LLMBackend` protocol (typed
completion records over plain JSON dictionaries), which is also what the
shipped fake in ``api.fake`` implements.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal, Protocol, cast

import httpx
from openai import (
    APIConnectionError,
    APIStatusError,
    AsyncOpenAI,
    InternalServerError,
    NotFoundError,
)
from openai.types.chat import (
    ChatCompletion,
    ChatCompletionMessageParam,
    ChatCompletionMessageToolCall,
    ChatCompletionToolParam,
)

from api.config import ApiSettings
from api.schemas import JsonValue
from common.errors import InternalError, UpstreamDependency, UpstreamUnavailableError

#: Bounded OGX reachability probe timeout (``GET /v1/health`` from the base).
OGX_PROBE_TIMEOUT_SECONDS = 3.0

WireMessage = dict[str, JsonValue]
WireTool = dict[str, JsonValue]


@dataclass(frozen=True)
class CompletionToolCall:
    """One tool call requested by the model (arguments as a JSON string)."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class CompletionMessage:
    """The assistant message of one completion round trip."""

    content: str | None
    tool_calls: list[CompletionToolCall]


@dataclass(frozen=True)
class CompletionUsage:
    """Token accounting for one completion round trip."""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class CompletionResponse:
    """What the agent loop needs from one chat.completions call."""

    message: CompletionMessage
    usage: CompletionUsage


class LLMBackend(Protocol):
    """The OGX chat-completions surface the agent loop drives."""

    async def complete(
        self,
        messages: Sequence[WireMessage],
        *,
        tools: Sequence[WireTool],
        tool_choice: Literal["auto", "required"],
    ) -> CompletionResponse:
        """One chat.completions round trip (``tool_choice`` is auto or required)."""
        ...


class OGXHealthProbe(Protocol):
    """The OGX reachability surface the app depends on."""

    async def check(self) -> bool:
        """Return True when OGX answers its health endpoint within the bound."""
        ...

    async def aclose(self) -> None:
        """Release the underlying client (lifespan shutdown)."""
        ...


class OGXProber:
    """Bounded OGX reachability probe (``GET /v1/health``), for the health route."""

    def __init__(self, *, client: httpx.AsyncClient, base_url: str) -> None:
        """Wrap a long-lived client (built via ``common.http``) and the OGX base."""
        self._client = client
        self._health_url = f"{base_url.rstrip('/')}/health"

    async def check(self) -> bool:
        """Return True when OGX answers its health endpoint within the bound."""
        try:
            response = await self._client.get(self._health_url)
        except (httpx.HTTPError, OSError):
            return False
        return response.status_code == 200

    async def aclose(self) -> None:
        """Close the underlying client (lifespan shutdown)."""
        await self._client.aclose()


class LLMClient:
    """The real OGX client: OpenAI SDK + model-id candidate resolution."""

    def __init__(self, *, client: AsyncOpenAI, model_candidates: Sequence[str]) -> None:
        """Wrap an ``AsyncOpenAI`` client and the candidate order to try."""
        self._client = client
        self._model_candidates = tuple(model_candidates)
        self._resolved_model: str | None = None

    @classmethod
    def from_settings(
        cls,
        settings: ApiSettings,
        *,
        client: AsyncOpenAI | None = None,
    ) -> LLMClient:
        """Build the OGX-pointed client from validated settings.

        ``client`` is the injection seam for tests (an ``AsyncOpenAI`` over a
        mock transport speaking the ogx-agent-api wire contract).
        """
        if client is not None:
            sdk_client = client
        else:
            sdk_client = AsyncOpenAI(
                base_url=settings.ogx_base_url,
                api_key=settings.ogx_api_key,
                timeout=settings.llm_timeout_seconds,
                max_retries=0,
            )
        return cls(client=sdk_client, model_candidates=settings.model_candidates)

    @property
    def resolved_model(self) -> str | None:
        """The in-process cached working model id (exposed for tests)."""
        return self._resolved_model

    @property
    def base_url(self) -> str:
        """The normalized OGX base URL the SDK client points at."""
        return str(self._client.base_url)

    async def aclose(self) -> None:
        """Close the underlying SDK client (lifespan shutdown)."""
        await self._client.close()

    async def complete(
        self,
        messages: Sequence[WireMessage],
        *,
        tools: Sequence[WireTool],
        tool_choice: Literal["auto", "required"],
    ) -> CompletionResponse:
        """One round trip; 404s walk the model-id candidates, other failures map."""
        if self._resolved_model is not None:
            try:
                response = await self._create(self._resolved_model, messages, tools, tool_choice)
            except NotFoundError:
                # The cached id stopped resolving (OGX re-registered the model);
                # clear it and fall through to the full candidate order.
                self._resolved_model = None
            else:
                return _parse_response(response)
        for candidate in self._model_candidates:
            try:
                response = await self._create(candidate, messages, tools, tool_choice)
            except NotFoundError:
                continue
            self._resolved_model = candidate
            return _parse_response(response)
        raise InternalError(
            "no OGX model id resolved; tried candidates: " + ", ".join(self._model_candidates)
        )

    async def _create(
        self,
        model: str,
        messages: Sequence[WireMessage],
        tools: Sequence[WireTool],
        tool_choice: Literal["auto", "required"],
    ) -> ChatCompletion:
        """One SDK call with the failure mapping from contracts/errors.md §4."""
        sdk_messages = cast(
            "list[ChatCompletionMessageParam]", [dict(message) for message in messages]
        )
        sdk_tools = cast("list[ChatCompletionToolParam]", [dict(tool) for tool in tools])
        try:
            return await self._client.chat.completions.create(
                model=model,
                messages=sdk_messages,
                tools=sdk_tools,
                tool_choice=tool_choice,
            )
        except NotFoundError:
            # Model-not-found drives the candidate fallback in complete();
            # only candidate exhaustion becomes the configuration 500.
            raise
        except APIConnectionError as exc:
            raise UpstreamUnavailableError(
                UpstreamDependency.OGX, f"OGX unreachable: {exc.__class__.__name__}"
            ) from exc
        except InternalServerError as exc:
            raise UpstreamUnavailableError(
                UpstreamDependency.OGX, "OGX returned a server error"
            ) from exc
        except APIStatusError as exc:
            raise InternalError(f"OGX rejected the request: HTTP {exc.status_code}") from exc


def _parse_response(response: ChatCompletion) -> CompletionResponse:
    """Parse the SDK response into loop-facing records (tolerating quirks)."""
    if not response.choices:
        raise InternalError("OGX returned no choices")
    message = response.choices[0].message
    # OGX speaks function tool calls only; the SDK union also carries the
    # custom-tool variant, which carries no function payload.
    raw_calls = cast("list[ChatCompletionMessageToolCall]", message.tool_calls or [])
    usage = response.usage
    return CompletionResponse(
        message=CompletionMessage(
            content=message.content,
            tool_calls=_merge_tool_call_fragments(raw_calls),
        ),
        usage=CompletionUsage(
            prompt_tokens=usage.prompt_tokens if usage else 0,
            completion_tokens=usage.completion_tokens if usage else 0,
            total_tokens=usage.total_tokens if usage else 0,
        ),
    )


def _merge_tool_call_fragments(
    raw_calls: Sequence[ChatCompletionMessageToolCall],
) -> list[CompletionToolCall]:
    """Merge tool-call entries sharing one id (multi-chunk argument quirk).

    Buffered (non-streamed) turns normally receive one complete entry per
    call, but providers that collapse streamed deltas into a list deliver the
    arguments of one call as several entries sharing its id; the fragments
    are concatenated in arrival order so exactly one call reaches validation.
    """
    merged: dict[str, CompletionToolCall] = {}
    order: list[str] = []
    for call in raw_calls:
        name = call.function.name or ""
        arguments = call.function.arguments or ""
        if call.id in merged:
            previous = merged[call.id]
            merged[call.id] = replace(
                previous, name=previous.name or name, arguments=previous.arguments + arguments
            )
        else:
            merged[call.id] = CompletionToolCall(id=call.id, name=name, arguments=arguments)
            order.append(call.id)
    return [merged[call_id] for call_id in order]
