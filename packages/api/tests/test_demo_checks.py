from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from telco_api.demo_checks import (
    DemoAuth,
    DemoCheck,
    DemoCheckError,
    DemoCheckReport,
    DemoCheckRunner,
    DemoExpectations,
    DemoResponse,
    HelmReleaseChecker,
    HttpDemoEndpoint,
    _async_main,
    fixture_demo_endpoint,
    run_demo_checks,
)


@pytest.mark.skipif(
    sys.gettrace() is not None,
    reason="SQLAlchemy's Cython cache-key traversal is incompatible with this coverage tracer",
)
async def test_fixture_endpoint_passes_all_three_demo_flows() -> None:
    async with fixture_demo_endpoint() as endpoint:
        checks = await DemoCheckRunner(
            endpoint,
            expectations=DemoExpectations(),
            poll_interval_seconds=0.001,
            timeout_seconds=30,
        ).run()

    assert [(check.name, check.passed) for check in checks] == [
        ("unauthorized access is rejected", True),
        ("authenticated health", True),
        ("scoring run and metrics", True),
        ("high churn explanation", True),
        ("fraud and churn overlap", True),
        ("priority region", True),
    ], checks[2].detail


async def test_demo_runner_passes_all_three_flows_with_scripted_endpoint() -> None:
    class HappyEndpoint:
        async def health(self) -> DemoResponse:
            return DemoResponse(200, {"status": "ok"}, {})

        async def metrics(self, *, authorized: bool = True) -> DemoResponse:
            if not authorized:
                return DemoResponse(401, {"detail": "unauthorized"}, {})
            return DemoResponse(
                200,
                {
                    "run": {
                        "id": "run-1",
                        "status": "completed",
                        "customer_count": 3,
                        "transaction_count": 3,
                        "churn_prediction_count": 3,
                        "fraud_prediction_count": 3,
                        "qoe_prediction_count": 3,
                        "fraud_count": 2,
                    },
                    "overall": {
                        "churn_rate": 2 / 3,
                        "fraud_count": 2,
                        "average_qoe": 3.0,
                    },
                    "regions": [
                        {"region": "north", "average_qoe": 4.0, "customer_count": 2},
                        {"region": "south", "average_qoe": 1.0, "customer_count": 1},
                    ],
                    "worst_region": {
                        "region": "south",
                        "average_qoe": 1.0,
                        "customer_count": 1,
                    },
                    "empty": False,
                },
                {},
            )

        async def start_scoring(self) -> DemoResponse:
            return DemoResponse(
                202,
                {
                    "id": "run-1",
                    "status": "running",
                    "customer_count": 0,
                    "transaction_count": 0,
                },
                {},
            )

        async def latest_scoring(self) -> DemoResponse:
            return DemoResponse(
                200,
                {
                    "id": "run-1",
                    "status": "completed",
                    "customer_count": 3,
                    "transaction_count": 3,
                },
                {},
            )

        async def chat(self, message: str, *, session_id: Any = None) -> DemoResponse:
            if "Why is churn high" in message:
                answer = (
                    "Churn evidence: customer-1 and customer-2. Fraud evidence: "
                    "customer-1. QoE evidence: north. Recommend a read-only review."
                )
            elif "review first" in message:
                answer = (
                    "Dollar weight review order: customer-1 (30), customer-2 (10). "
                    "Recommend a read-only review."
                )
            elif "fraud-flagged customers" in message:
                answer = (
                    "Overlap customer-1; churn-only customer-2; fraud-only customer-3. "
                    "Dollar weight order: customer-1 (30), customer-3 (20), "
                    "customer-2 (10). Recommend a read-only review."
                )
            else:
                answer = (
                    "Priority region south. QoE customer-3; churn customer-1; "
                    "fraud customer-3. Recommend a read-only review."
                )
            return DemoResponse(
                200,
                {
                    "session_id": "session-1",
                    "question": message,
                    "answer": answer,
                },
                {},
            )

    checks = await DemoCheckRunner(
        HappyEndpoint(),
        expectations=DemoExpectations(),
        poll_interval_seconds=0.001,
    ).run()

    assert all(check.passed for check in checks)


async def test_priority_region_scenario_uses_the_configured_outlier() -> None:
    async with fixture_demo_endpoint(priority_region="east") as endpoint:
        runner = DemoCheckRunner(
            endpoint,
            expectations=DemoExpectations(priority_region="east"),
        )
        detail = await runner._check_priority_region()

    assert detail == "priority-region answer identifies east"


async def test_runner_reports_specific_endpoint_failures() -> None:
    class BrokenEndpoint:
        async def health(self) -> DemoResponse:
            return DemoResponse(500, {"status": "unavailable"}, {})

        async def metrics(self, *, authorized: bool = True) -> DemoResponse:
            if not authorized:
                return DemoResponse(200, {"unexpected": True}, {})
            return DemoResponse(500, {}, {})

        async def start_scoring(self) -> DemoResponse:
            return DemoResponse(500, {"detail": "scoring unavailable"}, {})

        async def latest_scoring(self) -> DemoResponse:
            return DemoResponse(500, {"detail": "latest unavailable"}, {})

        async def chat(self, message: str, *, session_id: Any = None) -> DemoResponse:
            return DemoResponse(502, {"detail": "chat unavailable"}, {})

    checks = await DemoCheckRunner(
        BrokenEndpoint(),
        expectations=DemoExpectations(),
        timeout_seconds=0.1,
    ).run()

    assert not all(check.passed for check in checks)
    assert "expected rejection, received HTTP 200" in checks[0].detail
    assert "received HTTP 500" in checks[1].detail
    assert "received HTTP 500" in checks[2].detail
    assert "received HTTP 502" in checks[3].detail


def test_expectations_reject_unknown_fields() -> None:
    with pytest.raises(DemoCheckError, match="unknown expectation fields: extra"):
        DemoExpectations.from_json({"extra": 1})


def test_demo_auth_and_report_serialization() -> None:
    bearer = DemoAuth(bearer_token="token")
    cookie = DemoAuth(cookie="session=value")
    missing = DemoAuth()

    assert bearer.kind == "bearer"
    assert bearer.headers() == {"Authorization": "Bearer token"}
    assert cookie.kind == "cookie"
    assert cookie.headers() == {"Cookie": "session=value"}
    assert missing.kind == "missing"
    assert missing.headers() == {}

    report = DemoCheckReport(
        mode="fixture",
        target="local",
        authentication="bearer",
        llm_profile="on-cluster",
        llm_model_id="model",
        checks=(DemoCheck("check", True, "passed"), DemoCheck("failed", False, "detail")),
    )

    assert report.passed is False
    assert report.to_dict() == {
        "mode": "fixture",
        "target": "local",
        "authentication": "bearer",
        "llm_profile": "on-cluster",
        "llm_model_id": "model",
        "passed": False,
        "checks": [
            {"name": "check", "passed": True, "detail": "passed"},
            {"name": "failed", "passed": False, "detail": "detail"},
        ],
    }


async def test_http_endpoint_wraps_transport_and_body_failures() -> None:
    async def return_text(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(return_text), base_url="http://test"
    ) as client:
        endpoint = HttpDemoEndpoint(client, auth=DemoAuth(bearer_token="token"), target="raw")
        response = await endpoint.health()

    assert endpoint.target == "raw"
    assert response.body == {"raw": "not json"}

    async def return_list(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[1])

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(return_list), base_url="http://test"
    ) as client:
        endpoint = HttpDemoEndpoint(client, auth=DemoAuth())
        with pytest.raises(DemoCheckError, match="returned a non-object JSON body"):
            await endpoint.health()

    async def disconnect(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(disconnect), base_url="http://test"
    ) as client:
        endpoint = HttpDemoEndpoint(client, auth=DemoAuth())
        with pytest.raises(DemoCheckError, match="GET /healthz failed"):
            await endpoint.health()


async def test_runner_reports_unexpected_errors_and_missing_weights() -> None:
    class UnexpectedEndpoint:
        async def health(self) -> DemoResponse:
            raise RuntimeError("unexpected endpoint failure")

        async def metrics(self, *, authorized: bool = True) -> DemoResponse:
            return DemoResponse(200, {}, {})

        async def start_scoring(self) -> DemoResponse:
            return DemoResponse(202, {}, {})

        async def latest_scoring(self) -> DemoResponse:
            return DemoResponse(200, {}, {})

        async def chat(self, message: str, *, session_id: Any = None) -> DemoResponse:
            return DemoResponse(200, {}, {})

    runner = DemoCheckRunner(UnexpectedEndpoint(), expectations=DemoExpectations())
    check = await runner._record("unexpected", runner._check_health)

    assert check.passed is False
    assert check.detail == "unexpected failure: unexpected endpoint failure"
    with pytest.raises(DemoCheckError, match="answer omitted dollar weights: \\[12.5\\]"):
        DemoCheckRunner._assert_dollar_weights("dollar weight", (12.5,))


async def test_helm_checker_verifies_deployed_on_cluster_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_run(self: HelmReleaseChecker, *arguments: str) -> dict[str, Any]:
        if arguments[0] == "status":
            return {"info": {"status": "deployed"}}
        return {
            "agent": {"llm": {"onCluster": True}},
            "ogx-ai": {"models": {"llama-3-1-8b-instruct": {"id": "model-id"}}},
            "llm-service": {"models": {"llama-3-1-8b-instruct": {"id": "model-id"}}},
        }

    monkeypatch.setattr(HelmReleaseChecker, "_run", fake_run)
    checker = HelmReleaseChecker("telco", "telco-agent")

    detail = await checker.verify(llm_profile="on-cluster", llm_model_id="model-id")

    assert detail == "Helm release telco is deployed with the on-cluster LLM profile"


async def test_helm_checker_reports_profile_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_run(self: HelmReleaseChecker, *arguments: str) -> dict[str, Any]:
        if arguments[0] == "status":
            return {"info": {"status": "deployed"}}
        return {"agent": {"llm": {"onCluster": False}}}

    monkeypatch.setattr(HelmReleaseChecker, "_run", fake_run)
    checker = HelmReleaseChecker("telco", "telco-agent")

    with pytest.raises(
        DemoCheckError,
        match="chart agent.llm.onCluster was False, expected True",
    ):
        await checker.verify(llm_profile="on-cluster", llm_model_id=None)


async def test_helm_command_failures_are_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailedProcess:
        returncode = 1

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"", b"cluster unavailable"

    async def failed_process(*arguments: str, **kwargs: Any) -> FailedProcess:
        return FailedProcess()

    monkeypatch.setattr(
        "telco_api.demo_checks.asyncio.create_subprocess_exec", failed_process
    )
    checker = HelmReleaseChecker("telco", "telco-agent")
    with pytest.raises(DemoCheckError, match="helm status telco failed: cluster unavailable"):
        await checker._run("status", "telco")

    class InvalidJsonProcess:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"[", b""

    async def invalid_json_process(*arguments: str, **kwargs: Any) -> InvalidJsonProcess:
        return InvalidJsonProcess()

    monkeypatch.setattr(
        "telco_api.demo_checks.asyncio.create_subprocess_exec", invalid_json_process
    )
    with pytest.raises(DemoCheckError, match="helm returned invalid JSON"):
        await checker._run("status", "telco")


async def test_live_runner_reports_missing_helm_and_unreachable_route() -> None:
    args = argparse.Namespace(
        fixture=False,
        live=True,
        base_url="http://127.0.0.1:1",
        bearer_token=None,
        cookie=None,
        llm_profile="on-cluster",
        llm_model_id=None,
        helm_release=None,
        helm_namespace="telco-agent",
        timeout_seconds=0.01,
        poll_interval_seconds=0.001,
        expectations_json=None,
        json_report=False,
    )

    report = await run_demo_checks(args)

    assert report.mode == "openshift"
    assert report.authentication == "missing"
    assert report.passed is False
    assert report.checks[0].detail == (
        "missing --helm-release or TELCO_HELM_RELEASE precondition"
    )
    assert all(not check.passed for check in report.checks[1:])


async def test_polling_reports_failed_and_timed_out_runs() -> None:
    class FailedRunEndpoint:
        async def latest_scoring(self) -> DemoResponse:
            return DemoResponse(
                200,
                {"id": "run-1", "status": "failed", "error_message": "model unavailable"},
                {},
            )

    failed_runner = DemoCheckRunner(FailedRunEndpoint(), expectations=DemoExpectations())
    with pytest.raises(DemoCheckError, match="scoring run failed: model unavailable"):
        await failed_runner._wait_for_completed_run("run-1")

    class RunningRunEndpoint:
        async def latest_scoring(self) -> DemoResponse:
            return DemoResponse(200, {"id": "run-1", "status": "running"}, {})

    running_runner = DemoCheckRunner(
        RunningRunEndpoint(),
        expectations=DemoExpectations(),
        timeout_seconds=0,
        poll_interval_seconds=0,
    )
    with pytest.raises(DemoCheckError, match="scoring run did not complete within 0 seconds"):
        await running_runner._wait_for_completed_run("run-1")


async def test_live_runner_reads_expectations_and_reports_missing_route(
    tmp_path: Path,
) -> None:
    expectations = tmp_path / "expectations.json"
    expectations.write_text(json.dumps({"customer_count": 4}))
    args = argparse.Namespace(
        fixture=False,
        live=True,
        base_url=None,
        bearer_token=None,
        cookie=None,
        llm_profile="remote",
        llm_model_id=None,
        helm_release=None,
        helm_namespace="telco-agent",
        timeout_seconds=0.01,
        poll_interval_seconds=0.001,
        expectations_json=expectations,
        json_report=False,
    )

    with pytest.raises(DemoCheckError, match="--base-url or TELCO_DEMO_BASE_URL"):
        await run_demo_checks(args)


async def test_async_main_reports_json_precondition_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "argv", ["telco-demo-checks", "--live", "--json-report"])

    exit_code = await _async_main()

    assert exit_code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "openshift"
    assert report["passed"] is False
    assert report["checks"] == [
        {
            "name": "harness preconditions",
            "passed": False,
            "detail": "--base-url or TELCO_DEMO_BASE_URL is required for live checks",
        }
    ]


async def test_async_main_prints_human_readable_report(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = DemoCheckReport(
        mode="fixture",
        target="local",
        authentication="fixture bearer",
        llm_profile="on-cluster",
        llm_model_id=None,
        checks=(DemoCheck("check", True, "passed"),),
    )

    async def fake_run_demo_checks(args: argparse.Namespace) -> DemoCheckReport:
        return report

    monkeypatch.setattr("telco_api.demo_checks.run_demo_checks", fake_run_demo_checks)
    monkeypatch.setattr(sys, "argv", ["telco-demo-checks", "--fixture"])

    exit_code = await _async_main()

    assert exit_code == 0
    assert capsys.readouterr().out.splitlines() == [
        "TELCO-8 demo checks — fixture — local",
        "[PASS] check: passed",
        "Summary: 1/1 checks passed",
    ]
