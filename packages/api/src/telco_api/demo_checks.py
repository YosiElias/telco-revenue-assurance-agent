from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Protocol
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from telco_api.agent import AgentChatService
from telco_api.app import create_app
from telco_api.scoring import ScoringService
from telco_data_store.models import Base, Customer, TelcoTransaction
from telco_prediction.churn import ChurnPrediction
from telco_prediction.fraud import FraudPrediction
from telco_prediction.qoe import QoePrediction


class DemoCheckError(RuntimeError):
    pass


@dataclass(frozen=True)
class DemoAuth:
    bearer_token: str | None = None
    cookie: str | None = None

    @property
    def kind(self) -> str:
        if self.bearer_token is not None:
            return "bearer"
        if self.cookie is not None:
            return "cookie"
        return "missing"

    def headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.bearer_token is not None:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        if self.cookie is not None:
            headers["Cookie"] = self.cookie
        return headers


@dataclass(frozen=True)
class DemoResponse:
    status_code: int
    body: dict[str, Any]
    headers: dict[str, str]


class DemoEndpoint(Protocol):
    async def health(self) -> DemoResponse: ...

    async def metrics(self, *, authorized: bool = True) -> DemoResponse: ...

    async def start_scoring(self) -> DemoResponse: ...

    async def latest_scoring(self) -> DemoResponse: ...

    async def chat(
        self, message: str, *, session_id: UUID | None = None
    ) -> DemoResponse: ...


@dataclass(frozen=True)
class DemoExpectations:
    customer_count: int = 3
    transaction_count: int = 3
    churn_rate: float = 2 / 3
    fraud_count: int = 2
    average_qoe: float = 3.0
    regions: dict[str, tuple[float, int]] | None = None
    priority_region: str = "south"
    region_customers: tuple[str, ...] = ("customer-3",)
    affected_customers: tuple[str, ...] = ("customer-1", "customer-2")
    review_order: tuple[str, ...] = ("customer-1", "customer-2")
    review_weights: tuple[float, ...] = (30.0, 10.0)
    overlap_customers: tuple[str, ...] = ("customer-1",)
    churn_only_customers: tuple[str, ...] = ("customer-2",)
    fraud_only_customers: tuple[str, ...] = ("customer-3",)
    overlap_review_order: tuple[str, ...] = ("customer-1", "customer-3", "customer-2")
    overlap_review_weights: tuple[float, ...] = (30.0, 20.0, 10.0)

    def __post_init__(self) -> None:
        if self.regions is None:
            object.__setattr__(
                self,
                "regions",
                {"north": (4.0, 2), "south": (1.0, 1)},
            )

    @classmethod
    def from_json(cls, value: dict[str, Any]) -> DemoExpectations:
        allowed = set(cls.__dataclass_fields__)
        unknown = set(value) - allowed
        if unknown:
            raise DemoCheckError(f"unknown expectation fields: {', '.join(sorted(unknown))}")
        return cls(**value)


@dataclass(frozen=True)
class DemoCheck:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class DemoCheckReport:
    mode: str
    target: str
    authentication: str
    llm_profile: str
    llm_model_id: str | None
    checks: tuple[DemoCheck, ...]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "target": self.target,
            "authentication": self.authentication,
            "llm_profile": self.llm_profile,
            "llm_model_id": self.llm_model_id,
            "passed": self.passed,
            "checks": [
                {
                    "name": check.name,
                    "passed": check.passed,
                    "detail": check.detail,
                }
                for check in self.checks
            ],
        }


class HttpDemoEndpoint:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        auth: DemoAuth,
        target: str = "http://demo-endpoint",
    ) -> None:
        self._client = client
        self._auth = auth
        self._target = target

    @property
    def target(self) -> str:
        return self._target

    async def _request(
        self,
        method: str,
        path: str,
        *,
        authorized: bool = True,
        json_body: dict[str, Any] | None = None,
    ) -> DemoResponse:
        headers = self._auth.headers() if authorized else {}
        try:
            response = await self._client.request(
                method,
                path,
                headers=headers,
                json=json_body,
            )
        except httpx.HTTPError as error:
            raise DemoCheckError(f"{method} {path} failed: {error}") from error
        try:
            body = response.json()
        except ValueError:
            body = {"raw": response.text}
        if not isinstance(body, dict):
            raise DemoCheckError(f"{method} {path} returned a non-object JSON body")
        return DemoResponse(
            status_code=response.status_code,
            body=body,
            headers={str(key): str(value) for key, value in response.headers.items()},
        )

    async def health(self) -> DemoResponse:
        return await self._request("GET", "/healthz")

    async def metrics(self, *, authorized: bool = True) -> DemoResponse:
        return await self._request("GET", "/api/metrics", authorized=authorized)

    async def start_scoring(self) -> DemoResponse:
        return await self._request("POST", "/api/scoring/runs")

    async def latest_scoring(self) -> DemoResponse:
        return await self._request("GET", "/api/scoring/runs/latest")

    async def chat(
        self, message: str, *, session_id: UUID | None = None
    ) -> DemoResponse:
        body: dict[str, Any] = {"message": message}
        if session_id is not None:
            body["session_id"] = str(session_id)
        return await self._request("POST", "/api/chat/messages", json_body=body)


class _FixtureChurnPredictor:
    async def predict_churn(self, customer_ids: Sequence[str]) -> list[ChurnPrediction]:
        return [
            ChurnPrediction(
                customer_id=customer_id,
                churn_label="Will Churn"
                if customer_id in {"customer-1", "customer-2"}
                else "Will Not Churn",
                probability=0.9 if customer_id in {"customer-1", "customer-2"} else 0.2,
            )
            for customer_id in customer_ids
        ]


class _FixtureFraudPredictor:
    async def predict_fraud(self, customer_ids: Sequence[str]) -> list[FraudPrediction]:
        return [
            FraudPrediction(
                transaction_id=f"transaction-{index}",
                customer_id=customer_id,
                fraud_label="Fraud"
                if customer_id in {"customer-1", "customer-3"}
                else "Non-Fraud",
                probability=0.95 if customer_id in {"customer-1", "customer-3"} else 0.05,
            )
            for index, customer_id in enumerate(customer_ids, start=1)
        ]


class _FixtureQoePredictor:
    async def predict_qoe(self, customer_ids: Sequence[str]) -> list[QoePrediction]:
        scores = {"customer-1": 5.0, "customer-2": 3.0, "customer-3": 1.0}
        return [
            QoePrediction(
                customer_id=customer_id,
                latitude=1.0,
                longitude=2.0,
                qoe_score=scores[customer_id],
            )
            for customer_id in customer_ids
        ]


class _FixtureAgentRuntime:
    def __init__(self, priority_region: str) -> None:
        self._priority_region = priority_region
        self.sessions: list[str] = []

    async def create_session(self, session_name: str) -> str:
        session_id = f"fixture-session-{len(self.sessions) + 1}"
        self.sessions.append(session_id)
        return session_id

    async def create_turn(self, *, session_id: str, messages: list[dict[str, Any]]) -> Any:
        question = str(messages[0]["content"])
        if "Why is churn high" in question:
            answer = (
                "Churn evidence: customer-1 and customer-2 are Will Churn. Fraud evidence: "
                "customer-1 is Fraud. QoE evidence: north averages 4.0. "
                "Recommend a read-only review."
            )
        elif "review first" in question:
            answer = (
                "Review order by synthetic dollar_weight: customer-1 (30), customer-2 (10). "
                "Churn, fraud, and QoE are separate dimensions. Recommend a read-only review."
            )
        elif "fraud-flagged customers" in question:
            answer = (
                "Overlap: customer-1 is both churn and fraud. Churn-only: customer-2. "
                "Fraud-only: customer-3. These model dimensions are separate. Review order by "
                "dollar weight: customer-1 (30), customer-3 (20), customer-2 (10). "
                "Recommend a read-only review."
            )
        else:
            answer = (
                f"Priority region: {self._priority_region}. QoE evidence: customer-3 has score "
                "1.0. Churn evidence: customer-1 and customer-2. Fraud evidence: customer-1 "
                "and customer-3. Recommend a read-only review."
            )
        return SimpleNamespace(output_text=answer)

    async def close(self) -> None:
        return None


@asynccontextmanager
async def fixture_demo_endpoint(
    *, priority_region: str = "south"
) -> AsyncIterator[HttpDemoEndpoint]:
    async def wake_async_sqlite() -> None:
        while True:
            await asyncio.sleep(0.01)

    heartbeat = asyncio.create_task(wake_async_sqlite())
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            session.add_all(
                [
                    Customer(
                        customer_id="customer-1",
                        dollar_weight=Decimal("30.00"),
                        latitude=1.0,
                        longitude=2.0,
                        region="north",
                        season="summer",
                        weather="clear",
                        plan_type="prepaid",
                        latest_billing_cycle_start=datetime.now(UTC),
                        latest_total_bill_amount=Decimal("60.00"),
                        latest_has_churned=True,
                        source_payload={},
                    ),
                    Customer(
                        customer_id="customer-2",
                        dollar_weight=Decimal("10.00"),
                        latitude=3.0,
                        longitude=4.0,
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
                        customer_id="customer-3",
                        dollar_weight=Decimal("20.00"),
                        latitude=5.0,
                        longitude=6.0,
                        region="south",
                        season="winter",
                        weather="snow",
                        plan_type="postpaid",
                        latest_billing_cycle_start=datetime.now(UTC),
                        latest_total_bill_amount=Decimal("40.00"),
                        latest_has_churned=False,
                        source_payload={},
                    ),
                    *(
                        TelcoTransaction(
                            transaction_id=f"transaction-{index}",
                            source_row_number=index,
                            customer_id=f"customer-{index}",
                            call_duration=float(index),
                            data_usage=float(index),
                            sms_count=index,
                            roaming_indicator=index % 2 == 0,
                            mobile_wallet_use=index % 2 == 0,
                            plan_type="prepaid" if index < 3 else "postpaid",
                            cost=float(index),
                            cellular_location_distance=float(index),
                            personal_pin_used=index % 2 == 0,
                            avg_call_duration=float(index),
                            avg_data_usage=float(index),
                            avg_cost=float(index),
                            fraud=index in {1, 3},
                            source_payload={},
                        )
                        for index in range(1, 4)
                    ),
                ]
            )
            await session.commit()

        scoring_service = ScoringService(
            session_factory,
            _FixtureChurnPredictor(),
            _FixtureFraudPredictor(),
            _FixtureQoePredictor(),
        )
        app = create_app(
            settings=None,
            session_factory=session_factory,
            scoring_service=scoring_service,
            chat_service=AgentChatService(_FixtureAgentRuntime(priority_region)),
        )
        app.state.settings = type(
            "FixtureSettings",
            (),
            {"access_token": "fixture-token", "trust_oauth_proxy": False},
        )()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://telco-fixture",
        ) as client:
            yield HttpDemoEndpoint(
                client,
                auth=DemoAuth(bearer_token="fixture-token"),
                target="local FastAPI fixture",
            )
    finally:
        await engine.dispose()
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass


class DemoCheckRunner:
    def __init__(
        self,
        endpoint: DemoEndpoint,
        *,
        expectations: DemoExpectations,
        poll_interval_seconds: float = 0.01,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._endpoint = endpoint
        self._expectations = expectations
        self._poll_interval_seconds = poll_interval_seconds
        self._timeout_seconds = timeout_seconds

    async def run(self) -> tuple[DemoCheck, ...]:
        return (
            await self._record("unauthorized access is rejected", self._check_unauthorized),
            await self._record("authenticated health", self._check_health),
            await self._record("scoring run and metrics", self._check_scoring),
            await self._record("high churn explanation", self._check_high_churn),
            await self._record("fraud and churn overlap", self._check_overlap),
            await self._record("priority region", self._check_priority_region),
        )

    async def _record(self, name: str, check: Any) -> DemoCheck:
        try:
            detail = await check()
        except DemoCheckError as error:
            return DemoCheck(name=name, passed=False, detail=str(error))
        except Exception as error:
            return DemoCheck(name=name, passed=False, detail=f"unexpected failure: {error}")
        return DemoCheck(name=name, passed=True, detail=detail)

    async def _check_unauthorized(self) -> str:
        response = await self._endpoint.metrics(authorized=False)
        location = response.headers.get("location", "")
        rejected = response.status_code in {401, 403} or (
            300 <= response.status_code < 400 and "oauth" in location.casefold()
        )
        self._require(rejected, f"expected rejection, received HTTP {response.status_code}")
        return f"unauthenticated metrics request rejected with HTTP {response.status_code}"

    async def _check_health(self) -> str:
        response = await self._endpoint.health()
        self._require(response.status_code == 200, f"received HTTP {response.status_code}")
        self._require(
            response.body.get("status") == "ok",
            f"unexpected health body: {response.body}",
        )
        return "authenticated Route health returned ok"

    async def _check_scoring(self) -> str:
        started = await self._endpoint.start_scoring()
        self._require(started.status_code == 202, f"received HTTP {started.status_code}")
        run_id = started.body.get("id")
        self._require(isinstance(run_id, str), "scoring response did not include run id")
        self._require(
            started.body.get("status") == "running",
            f"scoring started with status {started.body.get('status')!r}",
        )

        await self._wait_for_completed_run(run_id)
        metrics = await self._endpoint.metrics()
        self._require(metrics.status_code == 200, f"received HTTP {metrics.status_code}")
        self._require(
            metrics.body.get("run", {}).get("id") == run_id,
            "metrics did not use the run started by this check",
        )
        self._require(
            metrics.body.get("run", {}).get("status") == "completed",
            "latest run did not complete",
        )
        self._require(metrics.body.get("empty") is False, "metrics were empty")

        run = metrics.body["run"]
        expected_counts = {
            "customer_count": self._expectations.customer_count,
            "transaction_count": self._expectations.transaction_count,
            "churn_prediction_count": self._expectations.customer_count,
            "fraud_prediction_count": self._expectations.transaction_count,
            "qoe_prediction_count": self._expectations.customer_count,
            "fraud_count": self._expectations.fraud_count,
        }
        for field, expected in expected_counts.items():
            self._require(
                run.get(field) == expected,
                f"run {field} was {run.get(field)!r}, expected {expected!r}",
            )

        overall = metrics.body.get("overall", {})
        self._require(
            self._number_matches(overall.get("churn_rate"), self._expectations.churn_rate),
            f"churn rate was {overall.get('churn_rate')!r}, "
            f"expected {self._expectations.churn_rate!r}",
        )
        self._require(
            self._number_matches(overall.get("average_qoe"), self._expectations.average_qoe),
            f"average QoE was {overall.get('average_qoe')!r}, "
            f"expected {self._expectations.average_qoe!r}",
        )

        regions = {
            region.get("region"): region
            for region in metrics.body.get("regions", [])
            if isinstance(region, dict)
        }
        self._require(
            set(regions) == set(self._expectations.regions or {}),
            f"regions were {sorted(regions)}, expected {sorted(self._expectations.regions or {})}",
        )
        for region, (average_qoe, customer_count) in (self._expectations.regions or {}).items():
            metric = regions[region]
            self._require(
                self._number_matches(metric.get("average_qoe"), average_qoe),
                f"{region} average QoE was {metric.get('average_qoe')!r}, "
                f"expected {average_qoe!r}",
            )
            self._require(
                metric.get("customer_count") == customer_count,
                f"{region} customer count was {metric.get('customer_count')!r}, "
                f"expected {customer_count!r}",
            )
        self._require(
            metrics.body.get("worst_region", {}).get("region")
            == self._expectations.priority_region,
            f"worst region was {metrics.body.get('worst_region')!r}, "
            f"expected {self._expectations.priority_region!r}",
        )
        return (
            f"run {run_id} completed with {self._expectations.customer_count} customers, "
            f"{self._expectations.transaction_count} transactions, and expected metrics"
        )

    async def _wait_for_completed_run(self, run_id: str) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + self._timeout_seconds
        while True:
            response = await self._endpoint.latest_scoring()
            self._require(response.status_code == 200, f"received HTTP {response.status_code}")
            run = response.body
            self._require(run.get("id") == run_id, "latest run id changed during polling")
            status = run.get("status")
            if status == "completed":
                return run
            if status == "failed":
                raise DemoCheckError(
                    f"scoring run failed: {run.get('error_message') or 'no error message'}"
                )
            if asyncio.get_running_loop().time() >= deadline:
                raise DemoCheckError(
                    f"scoring run did not complete within {self._timeout_seconds} seconds"
                )
            await asyncio.sleep(self._poll_interval_seconds)

    async def _check_high_churn(self) -> str:
        first = await self._send_chat(
            "Why is churn high in the latest scoring run? Use churn, fraud, and QoE evidence."
        )
        follow_up = await self._send_chat(
            "Which at-risk customers should we review first by synthetic dollar_weight?",
            session_id=first["session_id"],
        )
        answer = f"{first['answer']} {follow_up['answer']}"
        self._assert_model_evidence(answer, ("churn", "fraud", "qoe"))
        self._assert_customers(answer, self._expectations.affected_customers)
        self._assert_order(answer, self._expectations.review_order)
        self._assert_dollar_weights(answer, self._expectations.review_weights)
        self._assert_recommendation(answer)
        return "high-churn answer covers all three models, affected customers, and review order"

    async def _check_overlap(self) -> str:
        response = await self._send_chat(
            "Are fraud-flagged customers also churning? Label each customer as overlap, "
            "churn-only, or fraud-only; account for dollar weight and recommend a review."
        )
        answer = response["answer"]
        self._assert_model_evidence(answer, ("churn", "fraud", "overlap"))
        self._assert_customers(
            answer,
            self._expectations.overlap_customers
            + self._expectations.churn_only_customers
            + self._expectations.fraud_only_customers,
        )
        self._assert_order(answer, self._expectations.overlap_review_order)
        self._assert_dollar_weights(answer, self._expectations.overlap_review_weights)
        self._assert_recommendation(answer)
        return "overlap answer separates model dimensions and orders the review by dollar weight"

    async def _check_priority_region(self) -> str:
        response = await self._send_chat(
            "Which region should we prioritize? Name the region, explain it with QoE, churn, "
            "and fraud evidence, and recommend a read-only review."
        )
        answer = response["answer"]
        self._require(
            self._expectations.priority_region.casefold() in answer.casefold(),
            f"answer did not identify priority region {self._expectations.priority_region!r}",
        )
        self._assert_model_evidence(answer, ("qoe", "churn", "fraud"))
        self._assert_customers(answer, self._expectations.region_customers)
        self._assert_recommendation(answer)
        return f"priority-region answer identifies {self._expectations.priority_region}"

    async def _send_chat(
        self, message: str, *, session_id: UUID | None = None
    ) -> dict[str, Any]:
        response = await self._endpoint.chat(message, session_id=session_id)
        self._require(response.status_code == 200, f"received HTTP {response.status_code}")
        body = response.body
        self._require(
            body.get("question") == message,
            f"chat echoed question {body.get('question')!r}",
        )
        answer = body.get("answer")
        self._require(isinstance(answer, str) and answer.strip(), "chat answer was empty")
        session_value = body.get("session_id")
        self._require(isinstance(session_value, str), "chat response did not include session id")
        if session_id is not None:
            self._require(
                session_value == str(session_id),
                "chat follow-up did not retain the session",
            )
        return body

    @staticmethod
    def _require(condition: bool, message: str) -> None:
        if not condition:
            raise DemoCheckError(message)

    @staticmethod
    def _number_matches(actual: Any, expected: float) -> bool:
        return isinstance(actual, (int, float)) and math.isclose(
            float(actual), expected, rel_tol=1e-9, abs_tol=1e-9
        )

    @staticmethod
    def _assert_model_evidence(answer: str, model_terms: Sequence[str]) -> None:
        normalized = answer.casefold()
        missing = [term for term in model_terms if term.casefold() not in normalized]
        DemoCheckRunner._require(not missing, f"answer omitted model evidence: {missing}")

    @staticmethod
    def _assert_customers(answer: str, customer_ids: Sequence[str]) -> None:
        missing = [customer_id for customer_id in customer_ids if customer_id not in answer]
        DemoCheckRunner._require(not missing, f"answer omitted affected customers: {missing}")

    @staticmethod
    def _assert_order(answer: str, customer_ids: Sequence[str]) -> None:
        positions: list[int] = []
        search_from = 0
        for customer_id in customer_ids:
            position = answer.find(customer_id, search_from)
            positions.append(position)
            if position >= 0:
                search_from = position + len(customer_id)
        DemoCheckRunner._require(
            all(position >= 0 for position in positions),
            "answer did not include every customer in the review order",
        )
        DemoCheckRunner._require(
            all(
                left < right
                for left, right in zip(positions, positions[1:], strict=False)
                if left >= 0 and right >= 0
            ),
            f"review order was {list(customer_ids)}, but answer positions were {positions}",
        )

    @staticmethod
    def _assert_dollar_weights(answer: str, weights: Sequence[float]) -> None:
        normalized = answer.casefold()
        DemoCheckRunner._require(
            "dollar" in normalized,
            "answer did not mention dollar weight",
        )
        missing: list[float] = []
        for weight in weights:
            weight_text = str(int(weight)) if weight.is_integer() else str(weight)
            pattern = rf"(?<!\d){re.escape(weight_text)}(?:\.0+)?(?!\d)"
            if re.search(pattern, answer) is None:
                missing.append(weight)
        DemoCheckRunner._require(
            not missing,
            f"answer omitted dollar weights: {missing}",
        )

    @staticmethod
    def _assert_recommendation(answer: str) -> None:
        normalized = answer.casefold()
        recommends = "recommend" in normalized or "should review" in normalized
        read_only = "read-only" in normalized or "read only" in normalized
        DemoCheckRunner._require(recommends, "answer did not provide a recommendation")
        DemoCheckRunner._require(read_only, "answer did not keep the advice read-only")


class HelmReleaseChecker:
    def __init__(self, release: str, namespace: str) -> None:
        self._release = release
        self._namespace = namespace

    async def verify(self, *, llm_profile: str, llm_model_id: str | None) -> str:
        status_payload = await self._run(
            "status",
            self._release,
            "--namespace",
            self._namespace,
            "--output",
            "json",
        )
        status = status_payload.get("info", {}).get("status", status_payload.get("status"))
        if status != "deployed":
            raise DemoCheckError(f"Helm release status was {status!r}, expected 'deployed'")

        values = await self._run(
            "get",
            "values",
            self._release,
            "--namespace",
            self._namespace,
            "--output",
            "json",
        )
        agent_values = values.get("agent", {})
        llm_values = agent_values.get("llm", {}) if isinstance(agent_values, dict) else {}
        on_cluster = llm_values.get("onCluster")
        expected_on_cluster = llm_profile == "on-cluster"
        if on_cluster is not expected_on_cluster:
            raise DemoCheckError(
                f"chart agent.llm.onCluster was {on_cluster!r}, expected {expected_on_cluster!r}"
            )

        ogx_model = (
            values.get("ogx-ai", {})
            .get("models", {})
            .get("llama-3-1-8b-instruct", {})
            .get("id")
        )
        if llm_model_id is not None and ogx_model != llm_model_id:
            raise DemoCheckError(
                f"OGX model id was {ogx_model!r}, expected {llm_model_id!r}"
            )
        if expected_on_cluster and llm_model_id is not None:
            llm_service_model = (
                values.get("llm-service", {})
                .get("models", {})
                .get("llama-3-1-8b-instruct", {})
                .get("id")
            )
            if llm_service_model != llm_model_id:
                raise DemoCheckError(
                    f"vLLM model id was {llm_service_model!r}, expected {llm_model_id!r}"
                )
        return (
            f"Helm release {self._release} is deployed with the {llm_profile} LLM profile"
        )

    async def _run(self, *arguments: str) -> dict[str, Any]:
        try:
            process = await asyncio.create_subprocess_exec(
                "helm",
                *arguments,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as error:
            raise DemoCheckError("helm executable is not available") from error
        stdout, stderr = await process.communicate()
        if process.returncode != 0:
            detail = stderr.decode(errors="replace").strip()
            raise DemoCheckError(f"helm {' '.join(arguments)} failed: {detail}")
        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError as error:
            raise DemoCheckError("helm returned invalid JSON") from error
        if not isinstance(payload, dict):
            raise DemoCheckError("helm returned a non-object JSON payload")
        return payload


def _environment_value(name: str) -> str | None:
    from os import environ

    value = environ.get(name)
    return value if value not in {None, ""} else None


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the TELCO-8 demo flow checks")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", action="store_true", help="run the local fixture endpoint")
    mode.add_argument("--live", action="store_true", help="run against an OpenShift Route")
    parser.add_argument(
        "--base-url",
        default=_environment_value("TELCO_DEMO_BASE_URL"),
        help="authenticated OpenShift Route URL",
    )
    parser.add_argument(
        "--bearer-token",
        default=_environment_value("TELCO_DEMO_BEARER_TOKEN"),
        help="bearer token for direct API authentication",
    )
    parser.add_argument(
        "--cookie",
        default=_environment_value("TELCO_DEMO_COOKIE"),
        help="authenticated OpenShift OAuth proxy cookie",
    )
    parser.add_argument(
        "--llm-profile",
        choices=("on-cluster", "remote"),
        default=_environment_value("TELCO_DEMO_LLM_PROFILE") or "on-cluster",
    )
    parser.add_argument(
        "--llm-model-id",
        default=_environment_value("TELCO_DEMO_LLM_MODEL_ID"),
        help="expected OGX and, when on-cluster, vLLM model id",
    )
    parser.add_argument(
        "--helm-release",
        default=_environment_value("TELCO_HELM_RELEASE"),
        help="Helm release used by the Factory deployment",
    )
    parser.add_argument(
        "--helm-namespace",
        default=_environment_value("TELCO_HELM_NAMESPACE") or "telco-agent",
    )
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    parser.add_argument("--poll-interval-seconds", type=float, default=1.0)
    parser.add_argument(
        "--expectations-json",
        type=Path,
        help="JSON file containing fixture-derived expected values",
    )
    parser.add_argument("--json-report", action="store_true")
    return parser


async def run_demo_checks(args: argparse.Namespace) -> DemoCheckReport:
    if args.expectations_json is not None:
        try:
            expectation_value = json.loads(args.expectations_json.read_text())
        except (OSError, json.JSONDecodeError) as error:
            raise DemoCheckError(f"could not read expectations: {error}") from error
        if not isinstance(expectation_value, dict):
            raise DemoCheckError("expectations JSON must contain an object")
        expectations = DemoExpectations.from_json(expectation_value)
    else:
        expectations = DemoExpectations()

    if args.fixture:
        async with fixture_demo_endpoint() as endpoint:
            checks = await DemoCheckRunner(
                endpoint,
                expectations=expectations,
                poll_interval_seconds=args.poll_interval_seconds,
                timeout_seconds=args.timeout_seconds,
            ).run()
        return DemoCheckReport(
            mode="fixture",
            target="local FastAPI fixture",
            authentication="fixture bearer",
            llm_profile=args.llm_profile,
            llm_model_id=args.llm_model_id,
            checks=checks,
        )

    if not args.base_url:
        raise DemoCheckError("--base-url or TELCO_DEMO_BASE_URL is required for live checks")

    auth = DemoAuth(bearer_token=args.bearer_token, cookie=args.cookie)
    checks: list[DemoCheck] = []
    if args.helm_release is None:
        checks.append(
            DemoCheck(
                name="Helm release status and LLM profile",
                passed=False,
                detail="missing --helm-release or TELCO_HELM_RELEASE precondition",
            )
        )
    else:
        helm_checker = HelmReleaseChecker(args.helm_release, args.helm_namespace)
        try:
            detail = await helm_checker.verify(
                llm_profile=args.llm_profile, llm_model_id=args.llm_model_id
            )
            checks.append(
                DemoCheck(
                    name="Helm release status and LLM profile", passed=True, detail=detail
                )
            )
        except DemoCheckError as error:
            checks.append(
                DemoCheck(
                    name="Helm release status and LLM profile",
                    passed=False,
                    detail=str(error),
                )
            )

    async with httpx.AsyncClient(base_url=args.base_url, timeout=args.timeout_seconds) as client:
        endpoint = HttpDemoEndpoint(client, auth=auth, target=args.base_url)
        checks.extend(
            await DemoCheckRunner(
                endpoint,
                expectations=expectations,
                poll_interval_seconds=args.poll_interval_seconds,
                timeout_seconds=args.timeout_seconds,
            ).run()
        )
    return DemoCheckReport(
        mode="openshift",
        target=args.base_url,
        authentication=auth.kind,
        llm_profile=args.llm_profile,
        llm_model_id=args.llm_model_id,
        checks=tuple(checks),
    )


async def _async_main() -> int:
    parser = build_argument_parser()
    args = parser.parse_args()
    try:
        report = await run_demo_checks(args)
    except DemoCheckError as error:
        report = DemoCheckReport(
            mode="fixture" if args.fixture else "openshift",
            target=str(args.base_url or "local FastAPI fixture"),
            authentication="missing",
            llm_profile=args.llm_profile,
            llm_model_id=args.llm_model_id,
            checks=(DemoCheck("harness preconditions", False, str(error)),),
        )

    if args.json_report:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(f"TELCO-8 demo checks — {report.mode} — {report.target}")
        for check in report.checks:
            marker = "PASS" if check.passed else "FAIL"
            print(f"[{marker}] {check.name}: {check.detail}")
        passed_count = sum(check.passed for check in report.checks)
        print(f"Summary: {passed_count}/{len(report.checks)} checks passed")
    return 0 if report.passed else 1


def main() -> None:
    raise SystemExit(asyncio.run(_async_main()))


if __name__ == "__main__":
    main()
