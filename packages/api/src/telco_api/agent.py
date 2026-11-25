from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from ogx_client import Configuration
from ogx_client.lib.agents.agent import AsyncAgent
from ogx_client.lib.agents.client_tool import ClientTool
from ogx_client.lib.agents.types import CompletionMessage, ToolResponse
from ogx_client.ogx_client import AsyncOgxClient
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from telco_api.scoring import ScoringService
from telco_api.settings import ApiSettings
from telco_data_store.fetch import ALL_FIELDS, CustomerDataFetcher


class AgentToolError(RuntimeError):
    pass


class ChatSessionError(RuntimeError):
    pass


class PredictionToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_ids: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)


class FetchCustomerDataInput(PredictionToolInput):
    fields: list[Annotated[str, Field(min_length=1)]] | None = None


AGENT_INSTRUCTIONS = """\
You are a read-only telco revenue-assurance analyst assistant.

Use only the four supplied Python tools for evidence. Prediction tools accept customer IDs,
never raw model features. Fetch accepts customer IDs and optional documented fields.
Before answering a concentration question, fetch the affected customers and call every
relevant prediction tool. Report the affected customer IDs, compare churn, fraud, and QoE
risk, rank customers by synthetic dollar_weight when that affects review priority, and
recommend a read-only review action. For fraud overlap, account for churn risk and dollar
weight. Never reveal model transport, database schema, credentials, or raw feature vectors.
If a tool reports an error, state that the evidence request failed and do not invent data.
"""


def _customer_id_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "string", "minLength": 1},
        "minItems": 1,
    }


class ValidatedClientTool(ClientTool):
    def __init__(
        self,
        *,
        name: str,
        description: str,
        input_model: type[BaseModel],
        schema: dict[str, Any],
        handler: Callable[..., Any],
    ) -> None:
        self._name = name
        self._description = description
        self._input_model = input_model
        self._schema = schema
        self._handler = handler

    def get_name(self) -> str:
        return self._name

    def get_description(self) -> str:
        return self._description

    def get_input_schema(self) -> dict[str, Any]:
        return self._schema

    def run_impl(self, **kwargs: Any) -> Any:
        raise NotImplementedError("telco tools are async only")

    async def async_run_impl(self, **kwargs: Any) -> Any:
        try:
            return await self._handler(**kwargs)
        except AgentToolError:
            raise
        except Exception as error:
            raise AgentToolError(f"{self._name} failed") from error

    async def async_run(self, message_history: list[CompletionMessage]) -> ToolResponse:
        last_message = message_history[-1]
        if len(last_message.tool_calls) != 1:
            raise AgentToolError(f"invalid {self._name} call")
        tool_call = last_message.tool_calls[0]
        try:
            arguments = json.loads(tool_call.arguments)
        except (TypeError, json.JSONDecodeError) as error:
            raise AgentToolError(
                f"invalid {self._name} arguments: expected a JSON object"
            ) from error
        if not isinstance(arguments, dict):
            raise AgentToolError(f"invalid {self._name} arguments: expected a JSON object")
        try:
            validated = self._input_model.model_validate(arguments)
        except ValidationError as error:
            details = "; ".join(
                f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                for item in error.errors()
            )
            raise AgentToolError(f"invalid {self._name} arguments: {details}") from error

        content = await self.async_run_impl(**validated.model_dump())
        return ToolResponse(
            call_id=tool_call.call_id,
            tool_name=tool_call.tool_name,
            content=json.dumps(content, ensure_ascii=False),
            metadata={},
        )


class AgentToolRegistry:
    def __init__(self, scoring_service: ScoringService, fetcher: CustomerDataFetcher) -> None:
        self._scoring_service = scoring_service
        self._fetcher = fetcher
        self._input_models: dict[str, type[BaseModel]] = {
            "predict_churn": PredictionToolInput,
            "predict_fraud": PredictionToolInput,
            "predict_qoe": PredictionToolInput,
            "fetch_customer_data": FetchCustomerDataInput,
        }
        self._handlers: dict[str, Callable[..., Any]] = {
            "predict_churn": self._predict_churn,
            "predict_fraud": self._predict_fraud,
            "predict_qoe": self._predict_qoe,
            "fetch_customer_data": self._fetch_customer_data,
        }
        self.tools = tuple(
            ValidatedClientTool(
                name=name,
                description=self._description(name),
                input_model=self._input_models[name],
                schema=self._schema(name),
                handler=self._handlers[name],
            )
            for name in self._input_models
        )

    @property
    def tool_names(self) -> frozenset[str]:
        return frozenset(self._input_models)

    async def dispatch(self, name: str, arguments: dict[str, Any]) -> Any:
        if name not in self._handlers:
            raise AgentToolError(f"unknown tool: {name}")
        model = self._input_models[name]
        try:
            validated = model.model_validate(arguments)
        except ValidationError as error:
            details = "; ".join(
                f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                for item in error.errors()
            )
            raise AgentToolError(f"invalid {name} arguments: {details}") from error
        values = validated.model_dump()
        try:
            return await self._handlers[name](**values)
        except AgentToolError:
            raise
        except Exception as error:
            raise AgentToolError(f"{name} failed") from error

    async def _predict_churn(self, customer_ids: Sequence[str]) -> list[dict[str, Any]]:
        predictions = await self._scoring_service.churn_predictor.predict_churn(customer_ids)
        return [prediction.model_dump(mode="json") for prediction in predictions]

    async def _predict_fraud(self, customer_ids: Sequence[str]) -> list[dict[str, Any]]:
        predictions = await self._scoring_service.fraud_predictor.predict_fraud(customer_ids)
        return [prediction.model_dump(mode="json") for prediction in predictions]

    async def _predict_qoe(self, customer_ids: Sequence[str]) -> list[dict[str, Any]]:
        predictions = await self._scoring_service.qoe_predictor.predict_qoe(customer_ids)
        return [prediction.model_dump(mode="json") for prediction in predictions]

    async def _fetch_customer_data(
        self, customer_ids: Sequence[str], fields: Sequence[str] | None = None
    ) -> dict[str, Any]:
        result = await self._fetcher.fetch_customer_data(customer_ids, fields)
        return result.model_dump(mode="json")

    @staticmethod
    def _description(name: str) -> str:
        descriptions = {
            "predict_churn": "Predict churn risk for a non-empty list of customer IDs.",
            "predict_fraud": "Predict fraud risk for all transactions belonging to customer IDs.",
            "predict_qoe": "Predict quality of experience for a non-empty list of customer IDs.",
            "fetch_customer_data": (
                "Fetch documented customer and transaction fields for customer IDs."
            ),
        }
        return descriptions[name]

    @staticmethod
    def _schema(name: str) -> dict[str, Any]:
        schema: dict[str, Any] = {
            "type": "object",
            "properties": {"customer_ids": _customer_id_schema()},
            "required": ["customer_ids"],
            "additionalProperties": False,
        }
        if name == "fetch_customer_data":
            schema["properties"]["fields"] = {
                "type": "array",
                "items": {"type": "string", "enum": sorted(ALL_FIELDS)},
            }
        return schema


class TelcoAsyncAgent(AsyncAgent):
    async def initialize(self) -> None:
        return None

    async def _run_single_tool(self, tool_call: Any) -> Any:
        if tool_call.tool_name not in self.client_tools:
            raise AgentToolError(f"unknown tool: {tool_call.tool_name}")
        return await super()._run_single_tool(tool_call)


class OgxAgentRuntime:
    def __init__(self, settings: ApiSettings, tool_registry: AgentToolRegistry) -> None:
        self._client = AsyncOgxClient(
            Configuration(
                host=settings.ogx_endpoint,
                timeout=settings.chat_timeout_seconds,
            )
        )
        self._agent = TelcoAsyncAgent(
            self._client,
            model=settings.ogx_model_id,
            instructions=AGENT_INSTRUCTIONS,
            tools=list(tool_registry.tools),
        )

    async def create_session(self, session_name: str) -> str:
        return await self._agent.create_session(session_name)

    async def create_turn(self, *, session_id: str, messages: list[dict[str, Any]]) -> Any:
        return await self._agent.create_turn(
            messages=messages,
            session_id=session_id,
            stream=False,
        )

    async def close(self) -> None:
        await self._client.close()


@dataclass
class _StoredChatSession:
    ogx_session_id: str
    created_at: datetime
    last_used_at: datetime


class AgentChatService:
    def __init__(self, agent_runtime: OgxAgentRuntime) -> None:
        self._agent_runtime = agent_runtime
        self._lock = asyncio.Lock()
        self._sessions: dict[tuple[str, UUID], _StoredChatSession] = {}

    async def send(self, *, analyst: str, session_id: UUID | None, message: str) -> dict[str, Any]:
        public_session_id = session_id or uuid4()
        session_key = (analyst, public_session_id)
        async with self._lock:
            stored_session = self._sessions.get(session_key)
            if session_id is not None and stored_session is None:
                raise ChatSessionError("chat session was not found")
            if stored_session is None:
                stored_session = _StoredChatSession(
                    ogx_session_id=await self._agent_runtime.create_session(
                        f"{analyst}:{public_session_id}"
                    ),
                    created_at=datetime.now(UTC),
                    last_used_at=datetime.now(UTC),
                )
                self._sessions[session_key] = stored_session

        try:
            response = await self._agent_runtime.create_turn(
                session_id=stored_session.ogx_session_id,
                messages=[{"role": "user", "content": message}],
            )
            answer = self._response_text(response)
        except AgentToolError:
            raise
        except Exception as error:
            raise ChatSessionError("chat request failed") from error

        stored_session.last_used_at = datetime.now(UTC)
        return {
            "session_id": public_session_id,
            "question": message,
            "answer": answer,
            "created_at": datetime.now(UTC),
        }

    async def close(self) -> None:
        await self._agent_runtime.close()

    @staticmethod
    def _response_text(response: Any) -> str:
        output_text = getattr(response, "output_text", None)
        if isinstance(output_text, str) and output_text.strip():
            return output_text.strip()
        raise ChatSessionError("chat response did not contain text")
