"""Shared fixtures and doubles for the backend API suite.

No ``conftest.py`` here on purpose: test-module basenames must stay globally
unique under the workspace's single mypy run, and ``packages/data`` already
owns ``conftest`` while ``packages/predictions`` owns ``_fixtures``. Test
files import this module explicitly (the predictions suite's pattern).

The fake OGX speaks the ``ogx-agent-api`` wire contract over an
``httpx2.MockTransport`` with scriptable responses (tool calls, malformed
arguments, 404s, slow responses, connection refusal), so the real
``LLMClient`` (OpenAI SDK) is exercised end to end with no network.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Sequence
from datetime import date
from typing import Any

import httpx2
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openai import AsyncOpenAI

from api.agent.llm_client import LLMBackend, LLMClient, OGXHealthProbe
from api.config import ApiSettings
from api.main import create_app
from api.schemas import JsonValue
from api.state import fake_service_factory
from common.errors import UpstreamDependency, UpstreamUnavailableError
from data import (
    CustomerFilters,
    CustomerRecord,
    DataService,
    InMemoryDataService,
    TransactionRecord,
)
from predictions import (
    ChurnPrediction,
    FakePredictionTools,
    FraudPrediction,
    PredictionTools,
    QoePrediction,
)

# -- settings and clients ---------------------------------------------------------


def test_settings(**overrides: float | int | str) -> ApiSettings:
    """Environment-free settings for tests (defaults from the work unit)."""
    values: dict[str, Any] = {
        "ogx_base_url": "http://ogx.test:8321/v1",
        "ogx_api_key": "fake",
    }
    values.update(overrides)
    return ApiSettings(**values)


def make_llm_client(fake_ogx: FakeOGX, settings: ApiSettings | None = None) -> LLMClient:
    """The real LLMClient over the fake OGX transport."""
    resolved = settings if settings is not None else test_settings()
    sdk_client = AsyncOpenAI(
        base_url=resolved.ogx_base_url,
        api_key=resolved.ogx_api_key,
        timeout=resolved.llm_timeout_seconds,
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(fake_ogx.handler)),
    )
    return LLMClient.from_settings(resolved, client=sdk_client)


# -- the fake OGX (ogx-agent-api wire contract) ------------------------------------


def tool_call_response(
    calls: Sequence[dict[str, str]],
    *,
    finish_reason: str = "stop",
    prompt_tokens: int = 100,
    completion_tokens: int = 20,
) -> dict[str, JsonValue]:
    """A chat.completions body returning tool calls (finish_reason may lie)."""
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {"name": call["name"], "arguments": call["arguments"]},
                        }
                        for call in calls
                    ],
                },
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def single_tool_call(
    call_id: str,
    name: str,
    arguments: str,
    *,
    finish_reason: str = "stop",
) -> dict[str, JsonValue]:
    """A one-call tool response (the common scripted step)."""
    return tool_call_response(
        [{"id": call_id, "name": name, "arguments": arguments}], finish_reason=finish_reason
    )


def final_response(
    content: str,
    *,
    prompt_tokens: int = 200,
    completion_tokens: int = 40,
) -> dict[str, JsonValue]:
    """A chat.completions body with the final answer (no tool calls)."""
    return {
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


class FakeOGX:
    """Scriptable OGX: serves responses in order, holding the last.

    Script entries are ``(kind, payload)`` pairs: ``("body", dict)`` serves a
    completion body, ``("status", int)`` answers with that HTTP status (404
    drives the model-id candidate fallback), ``("delay", seconds)`` sleeps
    before serving the next entry (deadline tests), and ``("error", message)``
    refuses the connection. ``models_ok`` restricts the model ids that
    resolve; every other id 404s (candidate-resolution tests).
    """

    def __init__(
        self,
        script: Sequence[tuple[str, Any]] | None = None,
        *,
        models_ok: Sequence[str] | None = None,
    ) -> None:
        """Capture the script and the set of model ids that resolve."""
        self._script: list[tuple[str, Any]] = list(script or [])
        self._position = 0
        self._models_ok = set(models_ok) if models_ok is not None else None
        self.requests: list[dict[str, Any]] = []
        self.not_found_models: list[str] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        """The MockTransport handler; scriptable per request."""
        body = _read_json(request)
        self.requests.append({"url": str(request.url), "body": body})
        model = str(body.get("model", ""))
        if self._models_ok is not None and model not in self._models_ok:
            self.not_found_models.append(model)
            return httpx2.Response(
                404,
                json={
                    "error": {
                        "message": f"model {model} not found",
                        "type": "invalid_request_error",
                    }
                },
            )
        kind, payload = self._next_entry()
        if kind == "status":
            return httpx2.Response(int(payload), json={"error": {"message": "scripted status"}})
        if kind == "error":
            raise httpx2.ConnectError(str(payload))
        if kind == "delay":
            time.sleep(float(payload))
            kind, payload = self._next_entry()
        assert kind == "body", f"unsupported script entry: {kind}"
        return httpx2.Response(200, json=payload)

    def _next_entry(self) -> tuple[str, Any]:
        """Advance the script, holding the last entry."""
        if not self._script:
            return ("status", 500)
        entry = self._script[min(self._position, len(self._script) - 1)]
        self._position += 1
        return entry

    @property
    def bodies(self) -> list[dict[str, Any]]:
        """The parsed request bodies in order."""
        return [request["body"] for request in self.requests]

    def messages_of(self, index: int) -> list[dict[str, Any]]:
        """The message list of the Nth chat.completions request."""
        return list(self.bodies[index].get("messages", []))


def _read_json(request: httpx2.Request) -> dict[str, Any]:
    """The request body as a dict (empty for non-JSON)."""
    raw = request.read()
    if not raw:
        return {}
    loaded: dict[str, Any] = json.loads(raw)
    return loaded


# -- doubles ------------------------------------------------------------------------


class StubProbe:
    """A static OGX health probe double."""

    def __init__(self, healthy: bool = True) -> None:
        """Capture the fixed answer."""
        self.healthy = healthy

    async def check(self) -> bool:
        """The fixed answer."""
        return self.healthy

    async def aclose(self) -> None:
        """Nothing to release."""


class CountingService(InMemoryDataService):
    """The shipped fake with call counters on the fetch paths (tool spies)."""

    def __init__(self) -> None:
        """Initialize the counters."""
        super().__init__()
        self.search_customers_calls = 0
        self.fetch_transactions_by_customer_calls = 0

    async def search_customers(
        self,
        filters: CustomerFilters,
        fields: Sequence[str] | None = None,
        limit: int | None = None,
    ) -> list[CustomerRecord]:
        """Count and delegate."""
        self.search_customers_calls += 1
        return await super().search_customers(filters, fields=fields, limit=limit)

    async def fetch_transactions_by_customer(
        self,
        customer_ids: Sequence[str],
        fields: Sequence[str] | None = None,
    ) -> list[TransactionRecord]:
        """Count and delegate."""
        self.fetch_transactions_by_customer_calls += 1
        return await super().fetch_transactions_by_customer(customer_ids, fields=fields)


class GatedChurnTools:
    """Prediction tools whose churn call blocks until a gate is released.

    Holds a scoring run mid-flight so a test can observe the processing
    state and hit other endpoints while the run is in progress; the gate is
    a threading.Event checked from the worker's loop. ``failing_qoe`` turns
    the QoE tool into a model-endpoint availability failure.
    """

    def __init__(self, *, failing_qoe: bool = False) -> None:
        """Capture the gate configuration."""
        self._inner: PredictionTools = FakePredictionTools()
        self._failing_qoe = failing_qoe
        self.gate = threading.Event()
        self.churn_calls = 0

    async def predict_churn(self, customer_ids: list[str]) -> list[ChurnPrediction]:
        """Block until released, then delegate."""
        self.churn_calls += 1
        while not self.gate.is_set():  # noqa: ASYNC110 - a threading.Event: released from the sync test thread
            await asyncio.sleep(0.005)
        return await self._inner.predict_churn(customer_ids)

    async def predict_fraud(self, transaction_ids: list[int]) -> list[FraudPrediction]:
        """Delegate."""
        return await self._inner.predict_fraud(transaction_ids)

    async def predict_qoe(self, customer_ids: list[str]) -> list[QoePrediction]:
        """Delegate, or raise the model-endpoint availability failure."""
        if self._failing_qoe:
            raise UpstreamUnavailableError(
                UpstreamDependency.QOE_MODEL, "qoe predictor unreachable"
            )
        return await self._inner.predict_qoe(customer_ids)


# -- app construction ----------------------------------------------------------------


def build_app(
    *,
    service: DataService | None = None,
    llm: LLMBackend | None = None,
    prediction_tools: PredictionTools | None = None,
    settings: ApiSettings | None = None,
    probe: OGXHealthProbe | None = None,
) -> FastAPI:
    """create_app over in-memory doubles (route-level tests)."""
    from api.fake import FakeLLMBackend, StaticOGXProbe

    resolved_service = service if service is not None else InMemoryDataService()
    resolved_settings = settings if settings is not None else test_settings()
    resolved_llm = llm if llm is not None else FakeLLMBackend()
    resolved_tools = prediction_tools if prediction_tools is not None else FakePredictionTools()
    resolved_probe = probe if probe is not None else StaticOGXProbe()
    return create_app(
        settings=resolved_settings,
        llm_client=resolved_llm,
        prediction_tools=resolved_tools,
        service_factory=fake_service_factory(resolved_service),
        ogx_probe=resolved_probe,
    )


def fake_ogx_app(
    fake_ogx: FakeOGX,
    service: DataService | None = None,
    **setting_overrides: float | int | str,
) -> tuple[FastAPI, LLMClient]:
    """A route-level app over the fake OGX (plus optional spied service)."""
    settings = test_settings(**setting_overrides)
    llm = make_llm_client(fake_ogx, settings)
    app = build_app(service=service, llm=llm, settings=settings)
    return app, llm


# -- data seeding ---------------------------------------------------------------------


def customer(
    customer_id: str,
    *,
    region: str = "region-01",
    plan_type: str = "postpaid",
    dollar_weight: float = 50.0,
    churn: int = 0,
) -> CustomerRecord:
    """A single-cycle customer with neutral defaults."""
    cycle = date(2026, 3, 1)
    return CustomerRecord(
        CustomerID=customer_id,
        BillingCycleStart=cycle,
        BillingCycleEnd=cycle,
        PaymentDueDate=cycle,
        LastInteractionDate=cycle,
        PaymentStatus="Paid",
        PrimaryIssueType="",
        SupportChannel="Phone",
        TotalBillAmount=dollar_weight,
        Churn=churn,
        latitude=10.0,
        longitude=20.0,
        region=region,
        season="Winter",
        weather="Clear",
        plan_type=plan_type,
        dollar_weight=dollar_weight,
        CallMinutes=200.0,
        DataUsageGB=30.0,
        SMSCount=100.0,
        InternetSessions=5.0,
        LateFee=0.0,
        DiscountsApplied=0.0,
        SupportInteractionCount=1.0,
        ResolutionTimeMinutes=60.0,
        SatisfactionScore=3.0,
        EscalationFlag=0.0,
    )


def transaction(
    transaction_id: int, customer_id: str, *, plan_type: str = "postpaid"
) -> TransactionRecord:
    """A transaction row for one customer."""
    return TransactionRecord(
        id=transaction_id,
        customer_id=customer_id,
        Call_Duration=12.5,
        Data_Usage=2.1,
        Sms_Count=4,
        Roaming_Indicator=0,
        MobileWallet_Use=1,
        Cost=3.42,
        Personal_Pin_Used=0,
        Cellular_Location_Distance=8.7,
        Avg_Call_Duration=12.1,
        Avg_Data_Usage=2.0,
        Avg_Cost=3.31,
        Plan_Type=plan_type,
        Fraud=0,
    )


def seeded_service(
    customers: Sequence[CustomerRecord],
    transactions: Sequence[TransactionRecord] = (),
) -> InMemoryDataService:
    """The shipped fake pre-seeded with the given rows."""
    service = InMemoryDataService()
    service.seed_customers(list(customers))
    service.seed_transactions(list(transactions))
    return service


def two_region_service(customers_per_region: int = 5) -> InMemoryDataService:
    """Customers across two regions, two transactions each."""
    regions = ["region-01"] * customers_per_region + ["region-07"] * customers_per_region
    customers = [
        customer(f"CUST-{index:03d}", region=region, dollar_weight=10.0 + index)
        for index, region in enumerate(regions)
    ]
    transactions: list[TransactionRecord] = []
    for index, row in enumerate(customers):
        assert row.CustomerID is not None and row.plan_type is not None  # full records
        transactions.append(transaction(1000 + index, row.CustomerID, plan_type=row.plan_type))
        transactions.append(transaction(2000 + index, row.CustomerID, plan_type=row.plan_type))
    return seeded_service(customers, transactions)


# -- polling helpers --------------------------------------------------------------------


def wait_for_run_status(
    client: TestClient,
    run_id: str,
    status: str,
    *,
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    """Poll until the run reaches ``status`` (fails the test on timeout)."""
    deadline = time.monotonic() + timeout_seconds
    detail: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/scoring/runs/{run_id}")
        assert response.status_code == 200, response.text
        detail = response.json()
        if detail.get("status") == status:
            return detail
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} never reached {status}; last: {detail}")
