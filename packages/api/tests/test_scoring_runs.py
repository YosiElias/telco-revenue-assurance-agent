"""Scoring-run behavior: the background worker, persistence and metrics.

The trigger/poll pair runs against the shipped in-memory data fake and the
shipped fake prediction tools; a gated tools double holds a run mid-flight so
the processing state and concurrent health checks are observable, and fresh
app instances over the same store simulate backend restarts.
"""

from __future__ import annotations

import asyncio
import time
from uuid import uuid4

import pytest
from _support import (
    GatedChurnTools,
    build_app,
    two_region_service,
    wait_for_run_status,
)
from fastapi.testclient import TestClient

import api.main
from data import InMemoryDataService
from predictions import FakePredictionTools


def test_full_store_run_lifecycle_with_concurrent_health_checks() -> None:
    """backend-ac-9: 202 promptly, persisted progress, completed with results."""
    service = two_region_service()
    tools = GatedChurnTools()
    app = build_app(service=service, prediction_tools=tools)
    with TestClient(app) as client:
        started = time.monotonic()
        trigger = client.post("/api/v1/scoring/runs")
        elapsed = time.monotonic() - started
        assert trigger.status_code == 202
        assert elapsed < 2.0  # the trigger responds promptly, never inline
        created = trigger.json()
        assert set(created) == {"run_id", "status", "created_at"}  # machine-readable id
        assert created["status"] == "pending"
        run_id = created["run_id"]

        # The run is held mid-flight (the gated churn call); while it is
        # processing, health checks still answer promptly.
        processing = wait_for_run_status(client, run_id, "processing")
        assert processing["total_customers"] == 10
        assert processing["processed_customers"] == 0
        assert tools.churn_calls == 1
        health_started = time.monotonic()
        health = client.get("/api/v1/health")
        health_elapsed = time.monotonic() - health_started
        assert health.status_code == 200
        assert health_elapsed < 2.0

        tools.gate.set()
        completed = wait_for_run_status(client, run_id, "completed")
        assert completed["total_customers"] == 10
        assert completed["processed_customers"] == 10
        assert completed["failed_customers"] == 0
        assert completed["error"] is None
        assert completed["finished_at"] is not None

        # The results are queryable from the database: the run's predictions
        # feed the metrics endpoint (asserted in detail below).
        metrics = client.get("/api/v1/metrics/summary").json()
        assert metrics["run_id"] == run_id


def test_list_scoring_runs_returns_summary_projections_most_recent_first() -> None:
    """The list route projects records to the 4 summary fields, 200 not 500.

    ScoringRunSummary is a deliberate projection of the 9-field record: the
    list route must validate the projected dump, not the full record dump
    (extra="forbid" turns the detail-only fields into a 500 INTERNAL_ERROR
    once any run exists — the live defect this test pins).
    """
    service = two_region_service()
    app = build_app(service=service, prediction_tools=FakePredictionTools())
    with TestClient(app) as client:
        first = client.post("/api/v1/scoring/runs").json()["run_id"]
        wait_for_run_status(client, first, "completed")
        second = client.post("/api/v1/scoring/runs").json()["run_id"]
        wait_for_run_status(client, second, "completed")

        response = client.get("/api/v1/scoring/runs")
        assert response.status_code == 200
        entries = response.json()
        assert [entry["run_id"] for entry in entries] == [second, first]  # most recent first
        for entry in entries:
            assert set(entry) == {"run_id", "status", "created_at", "finished_at"}
        assert entries[0]["status"] == "completed"
        assert entries[0]["finished_at"] is not None


def test_metrics_reflect_persisted_results_of_the_completed_run() -> None:
    """backend-ac-10: churn rate, fraud count, QoE by region, worst region."""
    service = two_region_service()
    app = build_app(service=service, prediction_tools=FakePredictionTools())
    with TestClient(app) as client:
        trigger = client.post("/api/v1/scoring/runs")
        run_id = trigger.json()["run_id"]
        completed = wait_for_run_status(client, run_id, "completed")
        assert completed["status"] == "completed"

        metrics = client.get("/api/v1/metrics/summary").json()
        assert metrics["run_id"] == run_id

        # Expected values computed from the same deterministic fake tools.
        customer_ids = [f"CUST-{index:03d}" for index in range(10)]
        regions = {
            f"CUST-{index:03d}": ("region-01" if index < 5 else "region-07") for index in range(10)
        }
        weights = {f"CUST-{index:03d}": 10.0 + index for index in range(10)}
        transaction_ids = [1000 + index for index in range(10)] + [
            2000 + index for index in range(10)
        ]
        reference = FakePredictionTools()
        churn = asyncio.run(reference.predict_churn(customer_ids))
        qoe = asyncio.run(reference.predict_qoe(customer_ids))
        fraud = asyncio.run(reference.predict_fraud(transaction_ids))

        churned = [item.customer_id for item in churn if item.label == "Will Churn"]
        assert metrics["customers_scored"] == 10
        assert metrics["transactions_scored"] == 20
        assert metrics["overall_churn_rate"] == len(churned) / 10
        assert metrics["fraud_count"] == sum(1 for item in fraud if item.label == "Fraud")
        assert metrics["revenue_at_risk"] == sum(weights[cid] for cid in churned)
        assert metrics["total_revenue_scored"] == sum(weights.values())

        by_region: dict[str, list[float]] = {}
        for item in qoe:
            if item.qoe is not None:
                by_region.setdefault(regions[item.customer_id], []).append(item.qoe)
        served_regions = {entry["region"]: entry for entry in metrics["avg_qoe_by_region"]}
        assert set(served_regions) == set(by_region)
        for region, values in by_region.items():
            assert served_regions[region]["avg_qoe"] == sum(values) / len(values)
            assert served_regions[region]["customers_scored"] == len(values)
        worst = min(
            by_region, key=lambda region: (sum(by_region[region]) / len(by_region[region]), region)
        )
        assert metrics["worst_region"] == worst


def test_metrics_before_any_run_are_200_with_nulls() -> None:
    """No completed run: the summary is all null (the shape never changes)."""
    service = two_region_service()
    app = build_app(service=service)
    with TestClient(app) as client:
        response = client.get("/api/v1/metrics/summary")
        assert response.status_code == 200
        body = response.json()
        assert body["run_id"] is None
        assert body["customers_scored"] is None
        assert body["overall_churn_rate"] is None
        assert body["avg_qoe_by_region"] is None
        assert body["worst_region"] is None
        assert body["revenue_at_risk"] is None


def test_run_state_survives_backend_restart_and_retrigger_starts_new_run() -> None:
    """backend-ac-9 (restart): persisted state queryable; a new run is new."""
    service = two_region_service()
    app_one = build_app(service=service, prediction_tools=FakePredictionTools())
    with TestClient(app_one) as client:
        first = client.post("/api/v1/scoring/runs").json()["run_id"]
        wait_for_run_status(client, first, "completed")

    # Simulated restart: a fresh app instance (fresh queue) over the same store.
    app_two = build_app(service=service, prediction_tools=FakePredictionTools())
    with TestClient(app_two) as client:
        detail = client.get(f"/api/v1/scoring/runs/{first}")
        assert detail.status_code == 200
        assert detail.json()["status"] == "completed"
        assert detail.json()["processed_customers"] == 10
        metrics = client.get("/api/v1/metrics/summary").json()
        assert metrics["run_id"] == first

        second = client.post("/api/v1/scoring/runs").json()["run_id"]
        assert second != first  # re-triggering starts a new run
        completed = wait_for_run_status(client, second, "completed")
        assert completed["processed_customers"] == 10
        metrics = client.get("/api/v1/metrics/summary").json()
        assert metrics["run_id"] == second  # metrics track the latest completed run


def test_interrupted_run_stays_in_last_persisted_state() -> None:
    """A run interrupted by a restart is queryable, not resumed (v1)."""
    service = two_region_service()
    # A run stuck mid-flight in the store (what a crash leaves behind).
    stuck = asyncio.run(service.create_scoring_run())
    asyncio.run(
        service.update_scoring_run(stuck.run_id, status="processing", processed_customers=4)
    )

    app = build_app(service=service, prediction_tools=FakePredictionTools())
    with TestClient(app) as client:
        time.sleep(0.3)  # the fresh worker's queue is empty; nothing resumes it
        detail = client.get(f"/api/v1/scoring/runs/{stuck.run_id}")
        assert detail.status_code == 200
        assert detail.json()["status"] == "processing"
        assert detail.json()["processed_customers"] == 4


def test_per_record_errors_isolate_and_the_run_continues() -> None:
    """Error slots count into failed_customers; the run still completes."""
    service = two_region_service()
    failing = {"CUST-003"}
    tools = FakePredictionTools(failing_customer_ids=frozenset(failing))
    app = build_app(service=service, prediction_tools=tools)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/scoring/runs").json()["run_id"]
        completed = wait_for_run_status(client, run_id, "completed")
        assert completed["failed_customers"] == 1
        assert completed["processed_customers"] == 10
        metrics = client.get("/api/v1/metrics/summary").json()
        assert metrics["customers_scored"] == 9  # the failed customer scored nothing


def test_model_endpoint_failure_becomes_failed_customers_not_a_failed_run() -> None:
    """errors.md §4: model unavailability mid-run is per-record error data."""
    service = two_region_service()
    tools = GatedChurnTools(failing_qoe=True)
    tools.gate.set()  # only the QoE tool fails; churn proceeds
    app = build_app(service=service, prediction_tools=tools)
    with TestClient(app) as client:
        run_id = client.post("/api/v1/scoring/runs").json()["run_id"]
        completed = wait_for_run_status(client, run_id, "completed")
        assert completed["status"] == "completed"  # not failed: the trigger already 202ed
        assert completed["failed_customers"] == 10  # every customer's QoE failed
        metrics = client.get("/api/v1/metrics/summary").json()
        assert metrics["customers_scored"] == 10  # churn predictions still persisted


def test_unknown_run_id_is_404_and_bad_uuid_is_400() -> None:
    """The error envelope on scoring-run lookups."""
    app = build_app()
    with TestClient(app) as client:
        missing = client.get(f"/api/v1/scoring/runs/{uuid4()}")
        assert missing.status_code == 404
        assert missing.json()["code"] == "NOT_FOUND"
        invalid = client.get("/api/v1/scoring/runs/not-a-uuid")
        assert invalid.status_code == 400
        assert invalid.json()["code"] == "VALIDATION_ERROR"
        assert invalid.json()["details"][0]["field"] == "run_id"


def test_health_503_when_a_dependency_is_unhealthy() -> None:
    """Readiness reflects bounded dependency health with the 503 envelope."""
    from _support import StubProbe

    class UnhealthyService(InMemoryDataService):
        """A database stub that always fails its health check."""

        async def health_check(self) -> bool:
            """Report the database as unreachable."""
            return False

    app = build_app(service=UnhealthyService(), probe=StubProbe(True))
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 503
        body = response.json()
        assert body["code"] == "UPSTREAM_UNAVAILABLE"
        assert body["details"][0]["field"] == "database"

    app = build_app(service=two_region_service(), probe=StubProbe(False))
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 503
        assert response.json()["details"][0]["field"] == "ogx"


def test_health_never_hangs_on_a_dead_database() -> None:
    """Each dependency check is bounded: a black-holed DB answers in time."""
    import asyncio

    class HangingService(InMemoryDataService):
        """A database stub whose health check never returns."""

        async def health_check(self) -> bool:
            """Block past any sane bound."""
            await asyncio.sleep(30.0)
            return True

    app = build_app(service=HangingService())
    app.state.api_state.health_check_timeout_seconds = 0.05
    with TestClient(app) as client:
        started = time.monotonic()
        response = client.get("/api/v1/health")
        elapsed = time.monotonic() - started
        assert response.status_code == 503
        assert response.json()["details"][0]["field"] == "database"
        assert elapsed < 5.0  # bounded, never a hang


def test_lifespan_starts_and_stops_services_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Data engine, prediction clients, scoring worker — reverse on shutdown.

    The KB engine-lifecycle gotcha: the manager is disposed on shutdown and a
    second startup/shutdown cycle succeeds (no import-time engine binding).
    """
    calls: list[tuple[str, object]] = []

    class StubManager:
        """A process-manager double recording the migration gate and disposal."""

        async def wait_for_migration(self, expected_version: str, timeout_seconds: float) -> None:
            """Record the gate."""
            calls.append(("wait_for_migration", expected_version))

        async def dispose(self) -> None:
            """Record the disposal."""
            calls.append(("dispose", None))

    async def fake_start_clients() -> None:
        """Record the client startup."""
        calls.append(("start_prediction_clients", None))

    async def fake_stop_clients() -> None:
        """Record the client shutdown."""
        calls.append(("stop_prediction_clients", None))

    def stub_manager() -> StubManager:
        """Build the process-manager double."""
        return StubManager()

    monkeypatch.setattr(api.main, "get_database_manager", stub_manager)
    monkeypatch.setattr(api.main, "start_prediction_clients", fake_start_clients)
    monkeypatch.setattr(api.main, "stop_prediction_clients", fake_stop_clients)
    monkeypatch.setenv("OGX_BASE_URL", "http://ogx.test:8321/v1")
    monkeypatch.setenv("OGX_API_KEY", "fake")
    monkeypatch.setenv("POSTGRES_HOST", "postgres.test")
    monkeypatch.setenv("POSTGRES_PORT", "5432")
    monkeypatch.setenv("POSTGRES_DB", "telco")
    monkeypatch.setenv("POSTGRES_USER", "telco")
    monkeypatch.setenv("POSTGRES_PASSWORD", "")

    app = api.main.create_app()  # real mode: every lifespan-managed service owned
    for _cycle in range(2):  # a second startup/shutdown cycle must succeed
        calls.clear()
        with TestClient(app):
            assert ("wait_for_migration", "002") in calls
            assert ("start_prediction_clients", None) in calls
            assert app.state.api_state.scoring.started
        assert ("stop_prediction_clients", None) in calls
        assert ("dispose", None) in calls
        assert not app.state.api_state.scoring.started
