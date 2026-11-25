from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from telco_api.agent import (
    AgentChatService,
    AgentToolError,
    AgentToolRegistry,
    ChatSessionError,
)
from telco_api.app import create_app
from telco_api.main import run
from telco_api.scoring import ScoringService
from telco_api.settings import ApiSettings, settings_from_env
from telco_data_store.fetch import create_customer_data_fetcher
from telco_data_store.models import Base, Customer, ScoringRun, TelcoTransaction
from telco_prediction.churn import ChurnPrediction
from telco_prediction.fraud import FraudPrediction
from telco_prediction.qoe import QoePrediction


class FakeChurnPredictor:
    def __init__(self) -> None:
        self.calls: list[Sequence[str]] = []
        self._cache: dict[tuple[str, ...], list[ChurnPrediction]] = {}

    async def predict_churn(self, customer_ids: Sequence[str]) -> list[ChurnPrediction]:
        cache_key = tuple(customer_ids)
        if cache_key in self._cache:
            return self._cache[cache_key]
        self.calls.append(customer_ids)
        predictions = [
            ChurnPrediction(
                customer_id=customer_id,
                churn_label="Will Churn" if customer_id == "customer-1" else "Will Not Churn",
                probability=0.9 if customer_id == "customer-1" else 0.1,
            )
            for customer_id in customer_ids
        ]
        self._cache[cache_key] = predictions
        return predictions


class FakeAgentRuntime:
    def __init__(self) -> None:
        self.sessions: list[str] = []
        self.turns: list[dict[str, Any]] = []
        self.fail_next = False

    async def create_session(self, session_name: str) -> str:
        session_id = f"ogx-session-{len(self.sessions) + 1}"
        self.sessions.append(session_id)
        return session_id

    async def create_turn(self, *, session_id: str, messages: list[dict[str, Any]]) -> Any:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("database schema and model endpoint leaked")
        self.turns.append({"session_id": session_id, "messages": messages})
        return SimpleNamespace(output_text=f"Analysis for {messages[0]['content']}")

    async def close(self) -> None:
        return None


class FakeFraudPredictor:
    def __init__(self) -> None:
        self.calls: list[Sequence[str]] = []

    async def predict_fraud(self, customer_ids: Sequence[str]) -> list[FraudPrediction]:
        self.calls.append(customer_ids)
        return [
            FraudPrediction(
                transaction_id=f"transaction-{index}",
                customer_id=customer_id,
                fraud_label="Fraud" if customer_id == "customer-1" else "Non-Fraud",
                probability=0.95 if customer_id == "customer-1" else 0.05,
            )
            for index, customer_id in enumerate(customer_ids, start=1)
        ]


class FakeQoePredictor:
    def __init__(self) -> None:
        self.calls = 0

    async def predict_qoe(self, customer_ids: Sequence[str]) -> list[QoePrediction]:
        self.calls += 1
        if self.calls == 2:
            raise RuntimeError("QoE inference endpoint failed")
        scores = {"customer-1": 4.0, "customer-2": 8.0}
        return [
            QoePrediction(
                customer_id=customer_id,
                latitude=1.0,
                longitude=2.0,
                qoe_score=scores[customer_id],
            )
            for customer_id in customer_ids
        ]


@pytest.fixture
async def api() -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, Any], FastAPI]]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async with session_factory() as session:
        session.add_all(
            [
                Customer(
                    customer_id="customer-1",
                    dollar_weight=Decimal("10.00"),
                    latitude=1.0,
                    longitude=2.0,
                    region="north",
                    season="summer",
                    weather="clear",
                    plan_type="prepaid",
                    latest_billing_cycle_start=datetime.now(UTC),
                    latest_total_bill_amount=Decimal("20.00"),
                    latest_has_churned=True,
                    source_payload={},
                ),
                Customer(
                    customer_id="customer-2",
                    dollar_weight=Decimal("20.00"),
                    latitude=3.0,
                    longitude=4.0,
                    region="south",
                    season="winter",
                    weather="snow",
                    plan_type="postpaid",
                    latest_billing_cycle_start=datetime.now(UTC),
                    latest_total_bill_amount=Decimal("40.00"),
                    latest_has_churned=False,
                    source_payload={},
                ),
                TelcoTransaction(
                    transaction_id="transaction-1",
                    source_row_number=1,
                    customer_id="customer-1",
                    call_duration=1.0,
                    data_usage=1.0,
                    sms_count=1,
                    roaming_indicator=False,
                    mobile_wallet_use=False,
                    plan_type="prepaid",
                    cost=1.0,
                    cellular_location_distance=1.0,
                    personal_pin_used=False,
                    avg_call_duration=1.0,
                    avg_data_usage=1.0,
                    avg_cost=1.0,
                    fraud=False,
                    source_payload={},
                ),
                TelcoTransaction(
                    transaction_id="transaction-2",
                    source_row_number=2,
                    customer_id="customer-2",
                    call_duration=2.0,
                    data_usage=2.0,
                    sms_count=2,
                    roaming_indicator=True,
                    mobile_wallet_use=True,
                    plan_type="postpaid",
                    cost=2.0,
                    cellular_location_distance=2.0,
                    personal_pin_used=True,
                    avg_call_duration=2.0,
                    avg_data_usage=2.0,
                    avg_cost=2.0,
                    fraud=False,
                    source_payload={},
                ),
            ]
        )
        await session.commit()

    predictors = {
        "churn": FakeChurnPredictor(),
        "fraud": FakeFraudPredictor(),
        "qoe": FakeQoePredictor(),
    }
    scoring_service = ScoringService(
        session_factory,
        predictors["churn"],
        predictors["fraud"],
        predictors["qoe"],
    )
    tool_registry = AgentToolRegistry(
        scoring_service, create_customer_data_fetcher(session_factory)
    )
    chat_runtime = FakeAgentRuntime()
    app = create_app(
        settings=ApiSettings(access_token="valid-token"),
        session_factory=session_factory,
        scoring_service=scoring_service,
        chat_service=AgentChatService(chat_runtime),
    )
    app.state.settings = ApiSettings(access_token="valid-token")
    app.state.chat_tool_registry = tool_registry
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, predictors, app
    await engine.dispose()


async def test_scoring_run_persists_metrics_for_new_sessions(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    client, predictors, app = api
    response = await client.post(
        "/api/scoring/runs", headers={"Authorization": "Bearer valid-token"}
    )
    await app.state.scoring_service.execute(UUID(response.json()["id"]))

    assert response.status_code == 202
    assert response.json()["status"] == "running"
    assert len(predictors["churn"].calls) == 1
    assert len(predictors["fraud"].calls) == 1

    metrics_response = await client.get(
        "/api/metrics", headers={"Authorization": "Bearer valid-token"}
    )
    assert metrics_response.status_code == 200
    metrics = metrics_response.json()
    assert metrics["run"]["status"] == "completed"
    assert metrics["overall"] == {"churn_rate": 0.5, "fraud_count": 1, "average_qoe": 6.0}
    assert metrics["worst_region"] == {
        "region": "north",
        "average_qoe": 4.0,
        "customer_count": 1,
    }


async def test_chat_requires_authentication_and_preserves_isolated_sessions(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    client, _, app = api
    chat_runtime = app.state.chat_service._agent_runtime

    unauthenticated = await client.post("/api/chat/messages", json={"message": "Why north?"})
    assert unauthenticated.status_code == 401

    first = await client.post(
        "/api/chat/messages",
        json={"message": "Why is churn concentrated in north?"},
        headers={"Authorization": "Bearer valid-token"},
    )
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["question"] == "Why is churn concentrated in north?"
    assert first_body["answer"] == "Analysis for Why is churn concentrated in north?"

    follow_up = await client.post(
        "/api/chat/messages",
        json={"session_id": first_body["session_id"], "message": "Rank those customers."},
        headers={"Authorization": "Bearer valid-token"},
    )
    assert follow_up.status_code == 200
    assert follow_up.json()["session_id"] == first_body["session_id"]
    assert chat_runtime.turns[0]["session_id"] == chat_runtime.turns[1]["session_id"]

    separate = await client.post(
        "/api/chat/messages",
        json={"message": "Start a separate investigation."},
        headers={"Authorization": "Bearer valid-token"},
    )
    assert separate.status_code == 200
    assert chat_runtime.turns[2]["session_id"] != chat_runtime.turns[0]["session_id"]

    service = app.state.chat_service
    with pytest.raises(ChatSessionError, match="chat session was not found"):
        await service.send(
            analyst="another-analyst",
            session_id=UUID(first_body["session_id"]),
            message="Attempt to reuse a session.",
        )


async def test_chat_failures_do_not_leak_internal_boundaries(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    client, _, app = api
    chat_runtime = app.state.chat_service._agent_runtime
    chat_runtime.fail_next = True

    response = await client.post(
        "/api/chat/messages",
        json={"message": "Why is fraud concentrated?"},
        headers={"Authorization": "Bearer valid-token"},
    )

    assert response.status_code == 502
    assert response.json() == {"detail": "chat request failed"}


async def test_agent_exposes_exactly_four_validated_cached_tools(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    _, predictors, app = api
    registry = app.state.chat_tool_registry
    assert registry.tool_names == {
        "predict_churn",
        "predict_fraud",
        "predict_qoe",
        "fetch_customer_data",
    }
    assert len(registry.tools) == 4
    for tool in registry.tools:
        assert tool.get_input_schema()["additionalProperties"] is False

    first_churn = await registry.dispatch(
        "predict_churn", {"customer_ids": ["customer-1", "customer-2"]}
    )
    second_churn = await registry.dispatch(
        "predict_churn", {"customer_ids": ["customer-1", "customer-2"]}
    )
    assert first_churn == second_churn
    assert predictors["churn"].calls == [["customer-1", "customer-2"]]

    fraud = await registry.dispatch("predict_fraud", {"customer_ids": ["customer-1"]})
    qoe = await registry.dispatch("predict_qoe", {"customer_ids": ["customer-1"]})
    fetched = await registry.dispatch(
        "fetch_customer_data",
        {"customer_ids": ["customer-1"], "fields": ["customer_id", "dollar_weight"]},
    )
    assert [prediction["customer_id"] for prediction in fraud] == ["customer-1"]
    assert [prediction["customer_id"] for prediction in qoe] == ["customer-1"]
    assert fetched["customers"] == [{"customer_id": "customer-1", "dollar_weight": 10.0}]

    with pytest.raises(AgentToolError, match="invalid predict_churn arguments"):
        await registry.dispatch(
            "predict_churn", {"customer_ids": ["customer-1"], "features": [1.0]}
        )
    with pytest.raises(AgentToolError, match="unknown tool: fetch_raw_schema"):
        await registry.dispatch("fetch_raw_schema", {"customer_ids": ["customer-1"]})


async def test_empty_metrics_are_reported_without_authentication_leak(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    client, _, _ = api
    unauthenticated = await client.get("/api/metrics")
    assert unauthenticated.status_code == 401

    response = await client.get(
        "/api/metrics", headers={"Authorization": "Bearer valid-token"}
    )
    assert response.status_code == 200
    assert response.json() == {
        "run": None,
        "overall": {"churn_rate": None, "fraud_count": 0, "average_qoe": None},
        "regions": [],
        "worst_region": None,
        "empty": True,
    }


async def test_oauth_proxy_identity_is_trusted_only_when_configured(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    client, _, app = api
    app.state.settings = ApiSettings(trust_oauth_proxy=True)

    unauthenticated = await client.get("/api/metrics")
    assert unauthenticated.status_code == 401

    authenticated = await client.get(
        "/api/metrics", headers={"X-Forwarded-User": "analyst@example.com"}
    )
    assert authenticated.status_code == 200


async def test_failed_run_preserves_last_complete_metrics(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    client, _, app = api
    headers = {"Authorization": "Bearer valid-token"}
    first = await client.post("/api/scoring/runs", headers=headers)
    await app.state.scoring_service.execute(UUID(first.json()["id"]))
    second = await client.post("/api/scoring/runs", headers=headers)
    await app.state.scoring_service.execute(UUID(second.json()["id"]))

    assert first.status_code == 202
    assert second.status_code == 202

    metrics = (await client.get("/api/metrics", headers=headers)).json()
    assert metrics["run"]["status"] == "failed"
    assert metrics["overall"]["churn_rate"] == 0.5
    assert metrics["overall"]["fraud_count"] == 1
    assert metrics["overall"]["average_qoe"] == 6.0
    assert metrics["worst_region"]["region"] == "north"


async def test_health_and_latest_run_use_authorized_contracts(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    client, _, app = api
    headers = {"Authorization": "Bearer valid-token"}
    health = await client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    started = await client.post("/api/scoring/runs", headers=headers)
    await app.state.scoring_service.execute(UUID(started.json()["id"]))
    latest = await client.get("/api/scoring/runs/latest", headers=headers)

    assert latest.status_code == 200
    assert latest.json()["status"] == "completed"
    assert latest.json()["customer_count"] == 2


async def test_conflicting_run_returns_http_409(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    client, _, app = api
    async with app.state.scoring_service.session_factory() as session:
        session.add(ScoringRun(status="running", started_at=datetime.now(UTC)))
        await session.commit()

    response = await client.post(
        "/api/scoring/runs", headers={"Authorization": "Bearer valid-token"}
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "a scoring run is already in progress"}


async def test_default_lifespan_builds_scoring_service() -> None:
    settings = ApiSettings(access_token="token", database_url="sqlite+aiosqlite://")
    app = create_app(settings=settings)

    async with app.router.lifespan_context(app):
        assert app.state.settings is settings
        assert app.state.scoring_service is not None
        assert app.state.chat_service is not None
        assert app.state.scoring_service.churn_predictor.config.batch_size == 512
        assert app.state.scoring_service.fraud_predictor.config.batch_size == 1024
        assert app.state.scoring_service.qoe_predictor.config.batch_size == 1024
        assert app.state.scoring_service.churn_predictor.inference_client.endpoint == (
            settings.churn_endpoint
        )


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELCO_DATABASE_URL", "postgresql+asyncpg://db")
    monkeypatch.setenv("TELCO_API_ACCESS_TOKEN", "token")
    monkeypatch.delenv("TELCO_TRUST_OAUTH_PROXY", raising=False)
    monkeypatch.setenv("TELCO_CHURN_ENDPOINT", "http://churn")
    monkeypatch.setenv("TELCO_CHURN_MODEL_ID", "churn-model")
    monkeypatch.setenv("TELCO_CHURN_BATCH_SIZE", "7")
    monkeypatch.setenv("TELCO_FRAUD_ENDPOINT", "http://fraud")
    monkeypatch.setenv("TELCO_FRAUD_MODEL_ID", "fraud-model")
    monkeypatch.setenv("TELCO_FRAUD_BATCH_SIZE", "11")
    monkeypatch.setenv("TELCO_QOE_ENDPOINT", "http://qoe")
    monkeypatch.setenv("TELCO_QOE_MODEL_ID", "qoe-model")
    monkeypatch.setenv("TELCO_QOE_BATCH_SIZE", "13")
    monkeypatch.setenv("TELCO_PREDICTION_TIMEOUT_SECONDS", "3.5")
    monkeypatch.setenv("TELCO_OGX_ENDPOINT", "http://ogx:8321")
    monkeypatch.setenv("TELCO_OGX_MODEL_ID", "llama-model")
    monkeypatch.setenv("TELCO_CHAT_TIMEOUT_SECONDS", "45")

    settings = settings_from_env()

    assert settings.database_url == "postgresql+asyncpg://db"
    assert settings.access_token == "token"
    assert settings.trust_oauth_proxy is False
    assert settings.churn_endpoint == "http://churn"
    assert settings.churn_model_id == "churn-model"
    assert settings.churn_batch_size == 7
    assert settings.fraud_endpoint == "http://fraud"
    assert settings.fraud_model_id == "fraud-model"
    assert settings.fraud_batch_size == 11
    assert settings.qoe_endpoint == "http://qoe"
    assert settings.qoe_model_id == "qoe-model"
    assert settings.qoe_batch_size == 13
    assert settings.prediction_timeout_seconds == 3.5
    assert settings.ogx_endpoint == "http://ogx:8321"
    assert settings.ogx_model_id == "llama-model"
    assert settings.chat_timeout_seconds == 45


def test_settings_from_env_supports_oauth_proxy_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELCO_DATABASE_URL", "sqlite+aiosqlite://")
    monkeypatch.setenv("TELCO_TRUST_OAUTH_PROXY", "true")
    monkeypatch.delenv("TELCO_API_ACCESS_TOKEN", raising=False)

    settings = settings_from_env()

    assert settings.trust_oauth_proxy is True
    assert settings.access_token == ""


def test_server_entrypoint_uses_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, int]] = []

    def fake_run(app: str, *, host: str, port: int) -> None:
        calls.append((app, host, port))

    monkeypatch.setattr("uvicorn.run", fake_run)
    run()
    assert calls == [("telco_api.app:app", "0.0.0.0", 8000)]


async def test_prediction_coverage_rejects_each_incomplete_dimension(
    api: tuple[httpx.AsyncClient, dict[str, Any], FastAPI],
) -> None:
    _, _, app = api
    churn = ChurnPrediction(
        customer_id="customer-1", churn_label="Will Churn", probability=0.9
    )
    fraud = FraudPrediction(
        transaction_id="transaction-1",
        customer_id="customer-1",
        fraud_label="Fraud",
        probability=0.9,
    )
    qoe = QoePrediction(
        customer_id="customer-1", latitude=1.0, longitude=2.0, qoe_score=4.0
    )

    with pytest.raises(RuntimeError, match="churn model"):
        ScoringService._validate_prediction_coverage(
            customer_ids=["customer-1", "customer-2"],
            transaction_ids={"transaction-1"},
            churn_predictions=[churn],
            fraud_predictions=[fraud],
            qoe_predictions=[qoe, qoe],
        )
    with pytest.raises(RuntimeError, match="fraud model"):
        ScoringService._validate_prediction_coverage(
            customer_ids=["customer-1"],
            transaction_ids={"transaction-1", "transaction-2"},
            churn_predictions=[churn],
            fraud_predictions=[fraud],
            qoe_predictions=[qoe],
        )
    with pytest.raises(RuntimeError, match="QoE model"):
        ScoringService._validate_prediction_coverage(
            customer_ids=["customer-1"],
            transaction_ids={"transaction-1"},
            churn_predictions=[churn],
            fraud_predictions=[fraud],
            qoe_predictions=[],
        )
