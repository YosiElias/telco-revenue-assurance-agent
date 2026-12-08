"""api-http contract tests: served OpenAPI identity and the error envelope.

The served document must be shape-identical to ``contracts/openapi.yaml``
(the identity rules in its ``info.description``): operationIds from route
function names, models named after the component schemas, descriptions and
examples byte-exact, FastAPI's auto-422 suppressed, and request-validation
failures mapped to the 400 ``VALIDATION_ERROR`` envelope.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import pytest
import yaml
from _support import build_app
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

import api.main
from api.fake import create_fake_app
from api.main import create_app

#: The frozen contract, located from this test file (repo root above packages/).
FROZEN_CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "openapi.yaml"


def _frozen_document() -> dict[str, Any]:
    """The frozen contract as a parsed document."""
    return cast("dict[str, Any]", yaml.safe_load(FROZEN_CONTRACT.read_text()))


def test_served_openapi_is_shape_identical_to_the_frozen_contract() -> None:
    """backend-ac-1: served OpenAPI == contracts/openapi.yaml, exactly."""
    app = build_app()
    assert app.openapi() == _frozen_document()


def test_fake_app_serves_the_same_document() -> None:
    """The fake app the frontend tests against serves the identical document."""
    app = create_fake_app()
    assert app.openapi() == _frozen_document()


def test_no_422_anywhere_validation_failures_are_400_envelopes() -> None:
    """Runtime validation failures answer 400 VALIDATION_ERROR, never 422."""
    with TestClient(build_app()) as client:
        session = client.post("/api/v1/chat/sessions")
        assert session.status_code == 201
        session_id = session.json()["session_id"]

        empty = client.post(f"/api/v1/chat/sessions/{session_id}/messages", json={"content": ""})
        assert empty.status_code == 400
        assert empty.json()["code"] == "VALIDATION_ERROR"
        assert empty.json()["message"] == "Request validation failed"
        assert empty.json()["details"] == [
            {"field": "content", "message": "String should have at least 1 character"}
        ]

        oversized = client.post(
            f"/api/v1/chat/sessions/{session_id}/messages", json={"content": "x" * 8001}
        )
        assert oversized.status_code == 400
        assert oversized.json()["code"] == "VALIDATION_ERROR"
        assert oversized.json()["details"][0]["field"] == "content"

        bad_run_id = client.get("/api/v1/scoring/runs/not-a-uuid")
        assert bad_run_id.status_code == 400
        assert bad_run_id.json()["code"] == "VALIDATION_ERROR"
        assert bad_run_id.json()["details"][0]["field"] == "run_id"


def test_route_map_covers_the_contract_with_no_catch_all() -> None:
    """Every contract path/method is a concrete route; nothing swallows them.

    The KB router-order gotcha: a path catch-all registered before concrete
    routes swallows them. This app registers no catch-all at all — the
    assertion keeps it that way.
    """
    app = build_app()
    served = app.openapi()
    contract_paths = _frozen_document()["paths"]
    assert set(served["paths"]) == set(contract_paths)
    for path, item in contract_paths.items():
        assert set(served["paths"][path]) == set(item), path
    for route_context in iter_route_contexts(app.routes):
        route = route_context.original_route
        if not isinstance(route, APIRoute):
            continue
        assert "{" not in route.path or route.path.count("{") == route.path.count("}")
        assert ":path" not in route.path
    operation_ids = {
        operation["operationId"] for item in served["paths"].values() for operation in item.values()
    }
    assert operation_ids == {
        "get_health",
        "get_metrics_summary",
        "create_scoring_run",
        "list_scoring_runs",
        "get_scoring_run",
        "create_chat_session",
        "list_chat_sessions",
        "get_chat_session",
        "send_chat_message",
    }


def test_settings_fail_at_startup_naming_the_variable_not_at_import() -> None:
    """Import succeeds without env; app construction names the missing variable."""
    assert api.main.create_app is create_app  # imported cleanly, no settings at import
    with pytest.raises(Exception) as excinfo:
        create_app()
    assert "ogx_base_url" in str(excinfo.value)


def test_error_envelope_shape_on_not_found() -> None:
    """404s carry the envelope with code/message/details (null details here)."""
    with TestClient(build_app()) as client:
        response = client.get(f"/api/v1/scoring/runs/{uuid4()}")
        assert response.status_code == 404
        body = response.json()
        assert body["code"] == "NOT_FOUND"
        assert body["message"] == "Scoring run not found"
        assert body["details"] is None
        assert set(body) == {"code", "message", "details"}
