"""Shared fixtures and doubles for the prediction-tools suite.

No ``conftest.py`` here on purpose: test-module basenames must stay globally
unique under the workspace's single mypy run, and a second conftest would
collide with ``packages/data``'s. Test files import this module explicitly
(the same sibling-import pattern data's suite uses for its conftest).

Everything recorded here comes from the frozen contracts' examples: the
churn/fraud KServe V2 request and response bodies, the QoE Flask payload and
response, and the QoE 400 ``UNSEEN_CATEGORY_VALUE`` body.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from data import (
    ChurnFeaturesRecord,
    CustomerLocationRecord,
    CustomerRecord,
    DataService,
    InMemoryDataService,
    TransactionRecord,
)
from predictions import http as predictions_http
from predictions import runtime as prediction_runtime
from predictions import (
    set_prediction_data_service,
    start_prediction_clients,
    stop_prediction_clients,
)
from predictions.runtime import DataServiceFactory

# -- endpoint paths and test-only URLs -----------------------------------------

CHURN_INFER_PATH = "/v2/models/churn-lgbm/infer"
FRAUD_INFER_PATH = "/v2/models/fraud-rf/infer"
QOE_PREDICT_PATH = "/predict"

TEST_ENV = {
    "CHURN_INFERENCE_URL": "http://churn.test",
    "FRAUD_INFERENCE_URL": "http://fraud.test",
    "QOE_INFERENCE_URL": "http://qoe.test",
}

# -- recorded wire fixtures (from the frozen contracts' examples) ---------------

RECORDED_CHURN_REQUEST: dict[str, Any] = {
    "inputs": [
        {
            "name": "predict_input",
            "shape": [2, 14],
            "datatype": "FP64",
            "data": [
                245.0,
                38.2,
                120.0,
                6.0,
                61.4,
                0.0,
                0.0,
                5.5,
                2.0,
                0.7,
                45.0,
                3.0,
                0.0,
                0.5,
                180.5,
                22.7,
                95.0,
                3.0,
                55.2,
                1.0,
                4.5,
                0.0,
                4.0,
                0.6,
                90.0,
                2.0,
                1.0,
                0.2,
            ],
        }
    ],
    "outputs": [{"name": "predict_proba"}],
}

RECORDED_CHURN_RESPONSE: dict[str, Any] = {
    "outputs": [
        {
            "name": "predict_proba",
            "datatype": "FP64",
            "shape": [2, 2],
            "data": [0.812, 0.188, 0.2093, 0.7907],
        }
    ]
}

RECORDED_FRAUD_REQUEST: dict[str, Any] = {
    "inputs": [
        {
            "name": "predict_input",
            "shape": [1, 12],
            "datatype": "FP64",
            "data": [12.5, 2.1, 4, 0, 1, 3.42, 8.7, 0, 12.1, 2.0, 3.31, 1],
        }
    ],
    "outputs": [{"name": "predict_proba"}],
}

RECORDED_FRAUD_RESPONSE: dict[str, Any] = {
    "outputs": [
        {
            "name": "predict_proba",
            "datatype": "FP64",
            "shape": [1, 2],
            "data": [0.9631, 0.0369],
        }
    ]
}

RECORDED_QOE_REQUEST: dict[str, Any] = {
    "latitude": 48.8566,
    "longitude": 2.3522,
    "season": "Summer",
    "weather": "Clear",
}

RECORDED_QOE_RESPONSE: dict[str, Any] = {
    "qoe": 72.4,
    "satellites": 15,
    "download": 142.8,
    "upload": 12.6,
    "latency": 41.2,
}

RECORDED_QOE_UNSEEN_RESPONSE: dict[str, Any] = {
    "error": {
        "code": "UNSEEN_CATEGORY_VALUE",
        "field": "season",
        "value": "Monsoon",
        "allowed": ["Spring", "Summer", "Autumn", "Winter"],
    }
}

# -- fixture records ------------------------------------------------------------

_CYCLE = date(2026, 2, 5)


def _base_customer(customer_id: str) -> CustomerRecord:
    """A single-cycle customer with neutral defaults."""
    return CustomerRecord(
        CustomerID=customer_id,
        BillingCycleStart=_CYCLE,
        BillingCycleEnd=_CYCLE,
        PaymentDueDate=_CYCLE,
        LastInteractionDate=_CYCLE,
        PaymentStatus="Paid",
        PrimaryIssueType="",
        SupportChannel="Phone",
        TotalBillAmount=10.0,
        Churn=0,
        latitude=1.0,
        longitude=2.0,
        region="region-01",
        season="Winter",
        weather="Clear",
        plan_type="postpaid",
        dollar_weight=10.0,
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


def churn_customer(
    customer_id: str,
    *,
    total_bill_amount: float,
    payment_status: str,
    primary_issue_type: str,
    support_channel: str,
    call_minutes: float = 200.0,
    data_usage_gb: float = 30.0,
    sms_count: float = 100.0,
    internet_sessions: float = 5.0,
    late_fee: float = 0.0,
    discounts_applied: float = 0.0,
    support_interaction_count: float = 1.0,
    resolution_time_minutes: float = 60.0,
    satisfaction_score: float = 3.0,
    escalation_flag: float = 0.0,
) -> CustomerRecord:
    """A customer whose latest cycle row carries the given churn features."""
    return _base_customer(customer_id).model_copy(
        update={
            "TotalBillAmount": total_bill_amount,
            "PaymentStatus": payment_status,
            "PrimaryIssueType": primary_issue_type,
            "SupportChannel": support_channel,
            "CallMinutes": call_minutes,
            "DataUsageGB": data_usage_gb,
            "SMSCount": sms_count,
            "InternetSessions": internet_sessions,
            "LateFee": late_fee,
            "DiscountsApplied": discounts_applied,
            "SupportInteractionCount": support_interaction_count,
            "ResolutionTimeMinutes": resolution_time_minutes,
            "SatisfactionScore": satisfaction_score,
            "EscalationFlag": escalation_flag,
        }
    )


def qoe_customer(
    customer_id: str,
    *,
    latitude: float,
    longitude: float,
    season: str,
    weather: str,
) -> CustomerRecord:
    """A customer located at the given QoE input."""
    return _base_customer(customer_id).model_copy(
        update={
            "latitude": latitude,
            "longitude": longitude,
            "season": season,
            "weather": weather,
        }
    )


def recorded_fraud_transaction(transaction_id: int = 1001) -> TransactionRecord:
    """The transaction behind the fraud contract's recorded [1, 12] request."""
    return TransactionRecord(
        id=transaction_id,
        customer_id="CUST-FRAUD-1",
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
        Plan_Type="prepaid",
        Fraud=0,
    )


def churn_features_record(
    customer_id: str,
    *,
    total_bill_amount: float,
    payment_status: str,
    primary_issue_type: str,
    support_channel: str,
    call_minutes: float = 200.0,
    data_usage_gb: float = 30.0,
    sms_count: float = 100.0,
    internet_sessions: float = 5.0,
    late_fee: float = 0.0,
    discounts_applied: float = 0.0,
    support_interaction_count: float = 1.0,
    resolution_time_minutes: float = 60.0,
    satisfaction_score: float = 3.0,
    escalation_flag: float = 0.0,
) -> ChurnFeaturesRecord:
    """A churn-features row for direct (builder-level) tests."""
    return ChurnFeaturesRecord(
        CustomerID=customer_id,
        BillingCycleStart=_CYCLE,
        PaymentStatus=payment_status,
        PrimaryIssueType=primary_issue_type,
        SupportChannel=support_channel,
        TotalBillAmount=total_bill_amount,
        CallMinutes=call_minutes,
        DataUsageGB=data_usage_gb,
        SMSCount=sms_count,
        InternetSessions=internet_sessions,
        LateFee=late_fee,
        DiscountsApplied=discounts_applied,
        SupportInteractionCount=support_interaction_count,
        ResolutionTimeMinutes=resolution_time_minutes,
        SatisfactionScore=satisfaction_score,
        EscalationFlag=escalation_flag,
    )


def bulk_churn_customers(count: int) -> list[CustomerRecord]:
    """Distinct single-cycle customers for volume (chunking) tests."""
    return [
        churn_customer(
            f"CUST-BULK-{index:04d}",
            total_bill_amount=10.0 + index,
            payment_status="Paid",
            primary_issue_type="",
            support_channel="Phone",
        )
        for index in range(count)
    ]


#: The customer behind the recorded churn request's first row.
CHURN_CUSTOMER_1 = churn_customer(
    "CUST-CHURN-1",
    total_bill_amount=61.4,
    payment_status="Paid",
    primary_issue_type="Billing",
    support_channel="Chat",
    call_minutes=245.0,
    data_usage_gb=38.2,
    sms_count=120.0,
    internet_sessions=6.0,
    late_fee=0.0,
    discounts_applied=5.5,
    support_interaction_count=2.0,
    resolution_time_minutes=45.0,
    satisfaction_score=3.0,
    escalation_flag=0.0,
)

#: The customer behind the recorded churn request's second row.
CHURN_CUSTOMER_2 = churn_customer(
    "CUST-CHURN-2",
    total_bill_amount=55.2,
    payment_status="Unpaid",
    primary_issue_type="Service Quality",
    support_channel="Email",
    call_minutes=180.5,
    data_usage_gb=22.7,
    sms_count=95.0,
    internet_sessions=3.0,
    late_fee=4.5,
    discounts_applied=0.0,
    support_interaction_count=4.0,
    resolution_time_minutes=90.0,
    satisfaction_score=2.0,
    escalation_flag=1.0,
)

#: The customer behind the recorded QoE request.
QOE_CUSTOMER_1 = qoe_customer(
    "CUST-QOE-1", latitude=48.8566, longitude=2.3522, season="Summer", weather="Clear"
)

#: A second served QoE customer.
QOE_CUSTOMER_2 = qoe_customer(
    "CUST-QOE-2", latitude=10.0, longitude=20.0, season="Winter", weather="Snow"
)

#: A customer whose season is outside the encoder vocabulary.
QOE_CUSTOMER_UNSEEN = qoe_customer(
    "CUST-QOE-BAD", latitude=30.0, longitude=40.0, season="Monsoon", weather="Clear"
)

#: One customer scored by both churn and QoE (cross-model isolation).
SHARED_CUSTOMER = churn_customer(
    "CUST-SHARED",
    total_bill_amount=61.4,
    payment_status="Paid",
    primary_issue_type="Billing",
    support_channel="Chat",
).model_copy(
    update={
        "latitude": 48.8566,
        "longitude": 2.3522,
        "season": "Summer",
        "weather": "Clear",
    }
)

# -- doubles ---------------------------------------------------------------------


class FakeClock:
    """A controllable UTC clock (mocked-time TTL tests)."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)


class CountingFakeDataService(InMemoryDataService):
    """The shipped fake with call counters on the three prediction fetches."""

    def __init__(self) -> None:
        super().__init__()
        self.fetch_churn_features_calls = 0
        self.fetch_transactions_calls = 0
        self.fetch_customer_locations_calls = 0

    async def fetch_churn_features(self, customer_ids: Sequence[str]) -> list[ChurnFeaturesRecord]:
        self.fetch_churn_features_calls += 1
        return await super().fetch_churn_features(customer_ids)

    async def fetch_transactions(
        self,
        transaction_ids: Sequence[int],
        fields: Sequence[str] | None = None,
    ) -> list[TransactionRecord]:
        self.fetch_transactions_calls += 1
        return await super().fetch_transactions(transaction_ids, fields)

    async def fetch_customer_locations(
        self, customer_ids: Sequence[str]
    ) -> list[CustomerLocationRecord]:
        self.fetch_customer_locations_calls += 1
        return await super().fetch_customer_locations(customer_ids)


Responder = Callable[[httpx.Request], httpx.Response]


class ModelEndpointMock:
    """Records every request and serves configured responses per path."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict[str, Any]] = []
        self._responders: dict[str, Responder] = {}

    def route(self, path: str, responder: Responder) -> None:
        self._responders[path] = responder

    def count(self, path: str) -> int:
        return sum(1 for request in self.requests if request.url.path == path)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.bodies.append(json.loads(request.read()))
        responder = self._responders.get(request.url.path)
        if responder is None:
            return httpx.Response(500, text="no responder configured for this path")
        return responder(request)


class ClientFactorySpy:
    """Counts client constructions and the timeout each was built with."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self._handler = handler
        self.timeouts: list[float] = []

    def __call__(self, timeout_seconds: float) -> httpx.AsyncClient:
        self.timeouts.append(timeout_seconds)
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handler))


def recorded_response(body: dict[str, Any], status_code: int = 200) -> Responder:
    """Serve a recorded wire body verbatim."""

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json=body)

    return respond


def v2_positive_probabilities(probabilities: Sequence[float]) -> Responder:
    """Serve a predict_proba response cycling through the given positives."""

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.read())
        shape = payload["inputs"][0]["shape"]
        data: list[float] = []
        for row in range(shape[0]):
            positive = probabilities[row % len(probabilities)]
            data.extend((1.0 - positive, positive))
        return httpx.Response(
            200,
            json={
                "outputs": [
                    {
                        "name": "predict_proba",
                        "datatype": "FP64",
                        "shape": [shape[0], 2],
                        "data": data,
                    }
                ]
            },
        )

    return respond


def unreachable_endpoint() -> Responder:
    """Simulate an unreachable model endpoint (connection refused)."""

    def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused by the test responder")

    return respond


def service_factory(service: DataService) -> DataServiceFactory:
    """A data-service factory yielding one long-lived service instance."""

    @asynccontextmanager
    async def provide() -> AsyncIterator[DataService]:
        yield service

    return provide


def mock_client_factory(
    handler: Callable[[httpx.Request], httpx.Response],
) -> Callable[[float], httpx.AsyncClient]:
    """A client factory building MockTransport clients (no network)."""

    def create(timeout_seconds: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    return create


def seeded_service(
    customers: Sequence[CustomerRecord],
    transactions: Sequence[TransactionRecord] = (),
) -> CountingFakeDataService:
    """The counting fake pre-seeded with the given rows."""
    service = CountingFakeDataService()
    service.seed_customers(customers)
    service.seed_transactions(transactions)
    return service


async def start_test_runtime(
    monkeypatch: pytest.MonkeyPatch,
    mock: ModelEndpointMock,
    *,
    service: DataService,
    client_factory: Callable[[float], httpx.AsyncClient] | None = None,
    env: dict[str, str] | None = None,
) -> None:
    """Start the real runtime against test doubles (fake data, mock HTTP)."""
    for name, value in {**TEST_ENV, **(env or {})}.items():
        monkeypatch.setenv(name, value)
    set_prediction_data_service(service_factory(service))
    factory = client_factory if client_factory is not None else mock_client_factory(mock.handler)
    monkeypatch.setattr(predictions_http, "create_model_client", factory)
    await start_prediction_clients()


# -- module-state isolation ------------------------------------------------------


async def reset_prediction_state() -> None:
    """Reset the prediction module state between tests."""
    await stop_prediction_clients()
    prediction_runtime._CACHE = None
    prediction_runtime._RUNTIME = None


@pytest.fixture(autouse=True)
async def prediction_state() -> AsyncIterator[None]:
    """Isolated prediction runtime state around each importing test."""
    await reset_prediction_state()
    yield
    await reset_prediction_state()
