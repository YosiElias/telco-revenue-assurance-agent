"""Agent-loop behavior: the bounded OGX tool-calling round trip and its gotchas.

Every case runs the real loop — route-level through the fake OGX, or directly
against the registry — over the shipped in-memory data fake and
``FakePredictionTools``. The fake OGX speaks the ``ogx-agent-api`` wire
contract, including its documented quirks: finish_reason lying, malformed
JSON arguments, unknown tools, multi-chunk arguments, 404 model ids and
connection refusal.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, cast
from uuid import UUID

import pytest
from _support import (
    CountingService,
    FakeOGX,
    customer,
    fake_ogx_app,
    final_response,
    make_llm_client,
    seeded_service,
    single_tool_call,
    tool_call_response,
)
from fastapi.testclient import TestClient

from api.agent.context import MAX_HISTORY_MESSAGES
from api.agent.tools import ToolRegistry
from api.config import ApiSettings, normalize_ogx_base_url
from api.state import fake_service_factory
from data import ChatMessageWrite
from predictions import FakePredictionTools, QoePrediction

_FETCH_CALL = single_tool_call("call_1", "fetch_customer_data", '{"region": "region-07"}')
_FINAL = final_response("All three customers are in region-07.")
_fake_ogx_app = fake_ogx_app


def _start_session(client: TestClient) -> str:
    """Create a chat session and return its id."""
    response = client.post("/api/v1/chat/sessions")
    assert response.status_code == 201
    return str(response.json()["session_id"])


def test_tool_call_round_trip_executes_in_process_and_submits_tool_result() -> None:
    """backend-ac-2: a tool call round trip with the final answer and history."""
    service = CountingService()
    service.seed_customers(
        [customer(f"CUST-{index:03d}", region="region-07") for index in range(3)]
    )
    fake_ogx = FakeOGX([("body", _FETCH_CALL), ("body", _FINAL)])
    app, _llm = _fake_ogx_app(fake_ogx, service=service)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "Which customers are in region-07?"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["answer"] == "All three customers are in region-07."
        assert body["truncated"] is False
        assert body["session_id"] == session_id
        assert body["user_message_id"] != body["assistant_message_id"]
        (event,) = body["tool_events"]
        assert event["tool_name"] == "fetch_customer_data"
        assert event["status"] == "ok"
        assert event["error"] is None
        assert event["arguments"] == {"region": "region-07", "table": "customers"}
        assert event["result"]["row_count"] == 3
        assert "result_id" in event["result"]
        assert body["usage"]["llm_calls"] == 2
        assert body["usage"]["total_tokens"] == 120 + 240

        # The tool executed in-process (the spied data service) and its
        # compact result was submitted as a role:tool message.
        assert service.search_customers_calls == 1
        tool_messages = [m for m in fake_ogx.messages_of(1) if m["role"] == "tool"]
        (tool_message,) = tool_messages
        assert tool_message["tool_call_id"] == "call_1"
        assert tool_message["name"] == "fetch_customer_data"
        assert "result_id" in tool_message["content"]

        # The transcript persisted in append order: user, carrier, tool, answer.
        detail = client.get(f"/api/v1/chat/sessions/{session_id}").json()
        roles = [(m["role"], m["tool_name"]) for m in detail["messages"]]
        assert roles == [
            ("user", None),
            ("assistant", None),
            ("tool", "fetch_customer_data"),
            ("assistant", None),
        ]
        assert detail["messages"][1]["content"] == ""
        assert detail["session"]["title"] == "Which customers are in region-07?"


def test_malformed_json_arguments_become_tool_error_results() -> None:
    """backend-ac-3: malformed arguments never crash the turn."""
    fake_ogx = FakeOGX(
        [
            ("body", single_tool_call("call_1", "predict_churn", '{"customer_ids": [')),
            ("body", final_response("I could not read the arguments, so no churn data.")),
        ]
    )
    app, _llm = _fake_ogx_app(fake_ogx)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Churn risk?"}
        )
        assert response.status_code == 200
        body = response.json()
        (event,) = body["tool_events"]
        assert event["status"] == "error"
        assert "arguments" in (event["error"] or "")
        tool_message = next(m for m in fake_ogx.messages_of(1) if m["role"] == "tool")
        assert '"error"' in tool_message["content"]
        assert body["answer"] == "I could not read the arguments, so no churn data."


def test_unknown_tool_answered_with_error_dict_turn_continues() -> None:
    """backend-ac-3: unknown tool names become data, never an exception."""
    fake_ogx = FakeOGX(
        [
            ("body", single_tool_call("call_1", "predict_weather", '{"city": "Lyon"}')),
            ("body", final_response("No weather data is available in this system.")),
        ]
    )
    app, _llm = _fake_ogx_app(fake_ogx)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Weather?"}
        )
        assert response.status_code == 200
        body = response.json()
        # Unknown tools are never executed, so they carry no ToolEvent entry
        # (the response schema's tool_name enum holds the four tools only);
        # the error result is visible in the transcript instead.
        assert body["tool_events"] == []
        tool_message = next(m for m in fake_ogx.messages_of(1) if m["role"] == "tool")
        assert "Unknown tool: predict_weather" in tool_message["content"]
        assert body["answer"] == "No weather data is available in this system."
        detail = client.get(f"/api/v1/chat/sessions/{session_id}").json()
        assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "tool", "assistant"]


def test_finish_reason_stop_with_tool_calls_still_executes() -> None:
    """backend-ac-3: finish_reason lies — tool_calls are checked regardless."""
    service = CountingService()
    service.seed_customers([customer("CUST-000")])
    quirky = single_tool_call("call_1", "fetch_customer_data", '{"customer_ids": ["CUST-000"]}')
    choices = cast("list[dict[str, Any]]", quirky["choices"])
    assert choices[0]["finish_reason"] == "stop"  # the documented quirk
    fake_ogx = FakeOGX([("body", quirky), ("body", _FINAL)])
    app, _llm = _fake_ogx_app(fake_ogx, service=service)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Fetch the customer."}
        )
        assert response.status_code == 200
        assert response.json()["tool_events"][0]["status"] == "ok"
        assert service.search_customers_calls == 1


def test_iteration_cap_stops_gracefully_with_the_count() -> None:
    """backend-ac-4: an always-tool-calling model stops at AGENT_MAX_ITERATIONS."""
    churn = single_tool_call("call_c", "predict_churn", '{"customer_ids": ["CUST-000"]}')
    fraud = single_tool_call("call_f", "predict_fraud", '{"transaction_ids": [1001]}')
    fake_ogx = FakeOGX([("body", churn), ("body", fraud), ("body", churn)])
    app, _llm = _fake_ogx_app(fake_ogx, agent_max_iterations=3)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Score everything."}
        )
        assert response.status_code == 200
        body = response.json()
        assert "3 reasoning steps" in body["answer"]
        assert body["truncated"] is False
        assert body["usage"]["llm_calls"] == 3
        assert len(body["tool_events"]) == 3


def test_same_tool_detector_breaks_after_five_consecutive_calls() -> None:
    """backend-ac-4: five consecutive same-tool iterations stop the turn."""
    churn = single_tool_call("call_c", "predict_churn", '{"customer_ids": ["CUST-000"]}')
    fake_ogx = FakeOGX([("body", churn)])
    app, _llm = _fake_ogx_app(fake_ogx)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Churn risk?"}
        )
        assert response.status_code == 200
        body = response.json()
        assert "predict_churn" in body["answer"]
        assert "5 times" in body["answer"]
        assert body["usage"]["llm_calls"] == 5
        assert len(body["tool_events"]) == 5


def test_model_id_candidates_resolve_on_404_and_cache_in_process() -> None:
    """backend-ac-5: the first two candidates 404, the third works and is cached."""
    working = "meta-llama/Llama-3.1-8B-Instruct"
    fake_ogx = FakeOGX([("body", _FINAL)], models_ok=[working])
    app, _llm = _fake_ogx_app(fake_ogx)
    with TestClient(app) as client:
        session_id = _start_session(client)
        first = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Hello there."}
        )
        assert first.status_code == 200
        assert first.json()["answer"] == "All three customers are in region-07."
        # Candidates 1 and 2 were tried and rejected (404) before the third.
        assert fake_ogx.not_found_models == [
            "llama-3-1-8b-instruct/meta-llama/Llama-3.1-8B-Instruct",
            "llama-3-1-8b-instruct",
        ]
        assert fake_ogx.bodies[2]["model"] == working

        # The working id is cached in-process: the next turn sends it directly.
        second = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "And now?"}
        )
        assert second.status_code == 200
        assert len(fake_ogx.not_found_models) == 2
        assert fake_ogx.bodies[3]["model"] == working


def test_candidate_exhaustion_is_a_configuration_error_500() -> None:
    """All model-id candidates 404: 500 INTERNAL_ERROR (contracts/errors.md §4)."""
    fake_ogx = FakeOGX([("body", _FINAL)], models_ok=[])
    app, _llm = _fake_ogx_app(fake_ogx)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Hello?"}
        )
        assert response.status_code == 500
        body = response.json()
        assert body["code"] == "INTERNAL_ERROR"
        assert body["details"] is None


def test_base_url_normalization_accepts_every_documented_form() -> None:
    """backend-ac-6: every base-URL form resolves to .../v1, tcp:// never parsed."""
    cases = {
        "http://ogx-ai:8321": "http://ogx-ai:8321/v1",
        "http://ogx-ai:8321/": "http://ogx-ai:8321/v1",
        "http://ogx-ai:8321/v1": "http://ogx-ai:8321/v1",
        "http://ogx-ai:8321/v1/": "http://ogx-ai:8321/v1",
        "http://ogx-ai:8321/v1/chat/completions": "http://ogx-ai:8321/v1",
        "http://ogx-ai:8321/v1/chat/completions/": "http://ogx-ai:8321/v1",
    }
    for given, expected in cases.items():
        assert normalize_ogx_base_url(given) == expected, given


def test_k8s_injected_tcp_ogx_port_is_never_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    """backend-ac-6: the tcp:// OGX_PORT form never reaches the client URL."""
    monkeypatch.setenv("OGX_BASE_URL", "http://ogx-ai:8321")
    monkeypatch.setenv("OGX_API_KEY", "fake")
    monkeypatch.setenv("OGX_PORT", "tcp://10.0.0.1:8321")
    monkeypatch.setenv("OGX_SERVICE_PORT", "tcp://10.0.0.1:8321")
    settings = ApiSettings()
    assert settings.ogx_base_url == "http://ogx-ai:8321/v1"
    client = make_llm_client(FakeOGX([("body", _FINAL)]), settings)
    assert str(client.base_url).rstrip("/") == "http://ogx-ai:8321/v1"
    assert "tcp://" not in str(client.base_url)
    assert "chat/completions" not in str(client.base_url)


def test_unreachable_ogx_returns_structured_503_never_200_with_error() -> None:
    """backend-ac-7: an unreachable OGX maps to the 503 UPSTREAM_UNAVAILABLE envelope."""
    fake_ogx = FakeOGX([("error", "connection refused")])
    app, _llm = _fake_ogx_app(fake_ogx)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Hello?"}
        )
        assert response.status_code == 503
        body = response.json()
        assert body["code"] == "UPSTREAM_UNAVAILABLE"
        assert body["details"][0]["field"] == "ogx"
        assert "Traceback" not in response.text
        assert "ConnectError" not in response.text


def _seed_long_history(service: CountingService, session_id: str) -> None:
    """Seed 30 messages: 7 tool exchanges (4 each) plus a closing pair."""

    async def seed() -> None:
        writes: list[ChatMessageWrite] = []
        for index in range(7):
            writes.append(ChatMessageWrite(role="user", content=f"question-{index}"))
            writes.append(ChatMessageWrite(role="assistant", content=""))
            writes.append(
                ChatMessageWrite(
                    role="tool", content='{"row_count": 3}', tool_name="fetch_customer_data"
                )
            )
            writes.append(ChatMessageWrite(role="assistant", content=f"answer-{index}"))
        writes.append(ChatMessageWrite(role="user", content="closing-question"))
        writes.append(ChatMessageWrite(role="assistant", content="closing-answer"))
        await service.append_chat_messages(UUID(session_id), writes)

    asyncio.run(seed())


def test_history_windowing_keeps_tool_messages_atomic() -> None:
    """backend-ac-8: windowing drops oldest groups, never orphaning a tool result."""
    service = CountingService()
    fake_ogx = FakeOGX([("body", final_response("Done."))])
    app, _llm = _fake_ogx_app(fake_ogx, service=service)
    with TestClient(app) as client:
        session_id = _start_session(client)
        _seed_long_history(service, session_id)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Summarize."}
        )
        assert response.status_code == 200
        sent = fake_ogx.messages_of(0)
        assert sent[0]["role"] == "system"
        assert sent[-1]["role"] == "user"
        assert sent[-1]["content"] == "Summarize."
        history = sent[1:-1]
        assert len(history) < 30  # old groups were dropped
        assert len(history) <= MAX_HISTORY_MESSAGES
        assert all(m.get("content") != "question-0" for m in history)  # oldest dropped
        assert any(m.get("content") == "closing-question" for m in history)  # newest kept
        # Atomic grouping: every tool message follows its matching carrier.
        for index, message in enumerate(history):
            if message["role"] != "tool":
                continue
            carrier = history[index - 1]
            assert carrier["role"] == "assistant"
            call_ids = {call["id"] for call in carrier["tool_calls"]}
            assert message["tool_call_id"] in call_ids


def test_session_persistence_across_backend_restart() -> None:
    """backend-ac-13: turn 2 (fresh app) still sees turn 1 from the store."""
    service = seeded_service([customer("CUST-000", region="region-07")])
    first_ogx = FakeOGX([("body", _FETCH_CALL), ("body", _FINAL)])
    app_one, _llm_one = _fake_ogx_app(first_ogx, service=service)
    with TestClient(app_one) as client:
        session_id = _start_session(client)
        turn_one = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "Which customers are in region-07?"},
        )
        assert turn_one.status_code == 200

    # A fresh app instance (simulated restart) over the same store.
    second_ogx = FakeOGX(
        [("body", final_response("The customers I found earlier are in region-07."))]
    )
    app_two, _llm_two = _fake_ogx_app(second_ogx, service=service)
    with TestClient(app_two) as client:
        detail = client.get(f"/api/v1/chat/sessions/{session_id}")
        assert detail.status_code == 200
        assert [m["role"] for m in detail.json()["messages"]] == [
            "user",
            "assistant",
            "tool",
            "assistant",
        ]
        turn_two = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "Summarize that again."},
        )
        assert turn_two.status_code == 200
        sent = second_ogx.messages_of(0)
        contents = [m.get("content") for m in sent]
        assert "Which customers are in region-07?" in contents  # turn 1 context loaded
        assert "All three customers are in region-07." in contents
        # The rebuilt history keeps the carrier/tool structure of turn 1.
        tool_messages = [m for m in sent if m["role"] == "tool"]
        assert len(tool_messages) == 1
        (carrier,) = [m for m in sent if m.get("tool_calls")]
        assert tool_messages[0]["tool_call_id"] == carrier["tool_calls"][0]["id"]


def test_turn_deadline_returns_graceful_partial_response() -> None:
    """backend-ac-14: deadline expiry stops the loop with truncated true."""
    churn = single_tool_call("call_1", "predict_churn", '{"customer_ids": ["CUST-000"]}')
    fraud = single_tool_call("call_2", "predict_fraud", '{"transaction_ids": [1001]}')
    fake_ogx = FakeOGX([("body", churn), ("delay", 0.4), ("body", fraud)])
    app, _llm = _fake_ogx_app(fake_ogx, agent_turn_deadline_seconds=0.3)
    with TestClient(app) as client:
        session_id = _start_session(client)
        started = time.monotonic()
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Score everything."}
        )
        elapsed = time.monotonic() - started
        assert response.status_code == 200
        body = response.json()
        assert body["truncated"] is True
        assert body["answer"].startswith("[Turn deadline reached")
        assert "predict_churn" in body["answer"]  # partial answer built from the turn
        assert len(body["tool_events"]) == 1  # the first tool call completed
        assert elapsed < 5.0  # well inside any client budget


def test_plain_text_tool_call_gets_the_one_shot_required_nudge() -> None:
    """A textual tool call triggers tool_choice=required once, with a hint."""
    textual = final_response("I will call fetch_customer_data for region-07 now.")
    fetch = single_tool_call("call_1", "fetch_customer_data", '{"customer_ids": ["CUST-000"]}')
    fake_ogx = FakeOGX([("body", textual), ("body", fetch), ("body", _FINAL)])
    service = seeded_service([customer("CUST-000")])
    app, _llm = _fake_ogx_app(fake_ogx, service=service)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Region-07?"}
        )
        assert response.status_code == 200
        assert fake_ogx.bodies[1]["tool_choice"] == "required"
        nudge_messages = fake_ogx.messages_of(1)
        assert any(
            m["role"] == "user" and "tool-calling interface" in m["content"] for m in nudge_messages
        )
        assert response.json()["usage"]["llm_calls"] == 3
        # The corrective hint is wire-only: it never persists.
        detail = client.get(f"/api/v1/chat/sessions/{session_id}").json()
        assert all("tool-calling interface" not in (m["content"] or "") for m in detail["messages"])


def test_multi_chunk_tool_call_arguments_merge_into_one_call() -> None:
    """Recorded multi-chunk arguments (one id, several fragments) merge."""
    chunks = tool_call_response(
        [
            {"id": "call_split", "name": "predict_churn", "arguments": '{"customer'},
            {"id": "call_split", "name": "", "arguments": '_ids": ["CUST'},
            {"id": "call_split", "name": "", "arguments": '-001"]}'},
        ]
    )
    fake_ogx = FakeOGX([("body", chunks), ("body", _FINAL)])
    app, _llm = _fake_ogx_app(fake_ogx)
    with TestClient(app) as client:
        session_id = _start_session(client)
        response = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "Churn for CUST-001."}
        )
        assert response.status_code == 200
        (event,) = response.json()["tool_events"]
        assert event["arguments"] == {"customer_ids": ["CUST-001"]}
        assert event["status"] == "ok"
        assert event["result"]["scored"] == 1


async def test_tool_execution_timeout_becomes_an_error_result() -> None:
    """The per-tool asyncio.wait_for guard turns a stuck tool into data."""

    class SlowQoeTools(FakePredictionTools):
        """A QoE tool that exceeds the injected execution timeout."""

        async def predict_qoe(self, customer_ids: list[str]) -> list[QoePrediction]:
            """Sleep past the timeout, then answer (never reached)."""
            await asyncio.sleep(0.3)
            return await super().predict_qoe(customer_ids)

    registry = ToolRegistry(
        prediction_tools=SlowQoeTools(),
        data_service_factory=fake_service_factory(seeded_service([customer("CUST-000")])),
        execution_timeout_seconds=0.05,
    )
    execution = await registry.execute("predict_qoe", '{"customer_ids": ["CUST-000"]}')
    assert execution.status == "error"
    assert "timed out" in (execution.error or "")
    assert '"error"' in execution.llm_content
