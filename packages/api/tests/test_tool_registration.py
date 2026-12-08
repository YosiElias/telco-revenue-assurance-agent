"""Tool registration and bounding: exactly four tools, one execution point.

Covers the registry invariants (names, schemas, the cache-invisibility
architecture scan), the lightweight-reference protocol for bulky
``fetch_customer_data`` results (row cap, truncation marker, retrieval by
result_id with graceful re-fetch), and the validation failures that become
``role: tool`` error results instead of exceptions.
"""

from __future__ import annotations

import ast
import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from _support import customer, seeded_service

from api.agent.context import TRUNCATION_MARKER, truncate_result
from api.agent.tools import ResultStore, ToolRegistry
from api.main import ModulePredictionTools
from api.schemas import JsonValue
from api.state import fake_service_factory
from common.clock import Clock
from common.errors import ValidationError as ApplicationValidationError
from data import (
    CustomerFilters,
    CustomerRecord,
    DataService,
    InMemoryDataService,
)
from predictions import FakePredictionTools, PredictionTools

#: The four tool names, in the frozen contract's order.
TOOL_NAMES = ("predict_churn", "predict_fraud", "predict_qoe", "fetch_customer_data")


def _registry(
    service: InMemoryDataService | None = None,
    *,
    max_rows: int = 5000,
    max_chars: int = 8000,
    clock: Clock | None = None,
) -> ToolRegistry:
    """A registry over the shipped fakes."""
    resolved = service if service is not None else seeded_service([customer("CUST-000")])
    return ToolRegistry(
        prediction_tools=FakePredictionTools(),
        data_service_factory=fake_service_factory(resolved),
        clock=clock,
        max_rows=max_rows,
        max_chars=max_chars,
    )


def _names(registry: ToolRegistry) -> list[str]:
    """The registered tool names in registration order."""
    return list(registry.registered_names())


def test_exactly_four_tools_registered_in_contract_order() -> None:
    """backend-ac-12: the static registry holds exactly the four tools."""
    registry = _registry()
    tools = registry.openai_tools()
    assert len(tools) == 4
    assert _names(registry) == list(TOOL_NAMES)
    for tool in tools:
        assert tool["type"] == "function"
        function = cast("dict[str, Any]", tool["function"])
        assert function["name"] in TOOL_NAMES
        assert function["description"]
        parameters = cast("dict[str, Any]", function["parameters"])
        assert parameters["type"] == "object"
        assert "title" not in parameters


def test_tool_schemas_are_invariant_across_builds() -> None:
    """backend-ac-12: schemas are built once and never drift."""
    registry = _registry()
    first = registry.openai_tools()
    assert registry.openai_tools() is first  # cached, not rebuilt
    assert _registry().openai_tools() == first  # equal across registries


def test_loop_module_has_no_cache_imports_or_keys() -> None:
    """backend-ac-12: the cache is invisible to the agent loop (architecture test).

    The prediction cache lives behind the tool interface in
    ``packages/predictions``; the loop module must carry no cache import and
    no cache key anywhere in its source.
    """
    loop_file = Path(__file__).resolve().parents[1] / "src" / "api" / "agent" / "loop.py"
    assert loop_file.exists()
    source = loop_file.read_text()
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not any("cache" in module.lower() for module in imported), sorted(imported)
    assert "cache" not in source.lower()


def test_bulky_fetch_results_are_bounded_by_the_row_cap() -> None:
    """backend-ac-11: over-cap fetches return the compact reference with the marker."""
    service = seeded_service(
        [customer(f"CUST-{index:03d}", region="region-07") for index in range(8)]
    )
    registry = _registry(service, max_rows=5)
    execution = asyncio.run(registry.execute("fetch_customer_data", '{"region": "region-07"}'))
    assert execution.status == "ok"
    result = execution.result or {}
    assert result["row_count"] == 5  # the SQL LIMIT bound the fetch
    assert result["truncated"] is True
    assert result["table"] == "customers"
    assert result["status"] == "ok"
    assert len(cast("list[JsonValue]", result["preview"])) == 5  # at most 10 preview rows
    assert TRUNCATION_MARKER in str(result["message"])
    # The LLM receives the compact reference, never the raw row set.
    assert "result_id" in execution.llm_content
    assert TRUNCATION_MARKER in execution.llm_content


def test_full_payload_retrievable_by_result_id_with_graceful_re_fetch() -> None:
    """backend-ac-11: the store serves the payload; misses degrade to re-fetch."""
    service = seeded_service([customer(f"CUST-{index:03d}") for index in range(8)])
    registry = _registry(service, max_rows=4)
    execution = asyncio.run(registry.execute("fetch_customer_data", '{"region": "region-01"}'))
    result_id = str((execution.result or {})["result_id"])

    # The full (capped) payload is retrievable by result_id.
    payload = registry.result_store.get(result_id)
    assert payload is not None
    assert payload["row_count"] == 4
    assert len(cast("list[JsonValue]", payload["rows"])) == 4

    # A miss is graceful: unknown ids and expired entries return None, and
    # re-running the tool produces a fresh, retrievable reference.
    assert registry.result_store.get("not-a-result-id") is None
    clock = _FakeClock()
    ttl_store = ResultStore(clock=clock, ttl_seconds=60.0)
    expiring_id = ttl_store.put({"rows": []})
    clock.advance(61.0)
    assert ttl_store.get(expiring_id) is None

    again = asyncio.run(registry.execute("fetch_customer_data", '{"region": "region-01"}'))
    fresh_id = str((again.result or {})["result_id"])
    assert fresh_id != result_id
    assert registry.result_store.get(fresh_id) is not None


class _FakeClock:
    """A controllable UTC clock (mocked-time TTL tests)."""

    def __init__(self) -> None:
        """Start at a fixed instant."""
        self._now = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        """The current instant."""
        return self._now

    def advance(self, seconds: float) -> None:
        """Move time forward."""
        self._now = self._now + timedelta(seconds=seconds)


def test_validation_failures_become_tool_error_results() -> None:
    """Dispatch and argument failures are data, never exceptions."""
    registry = _registry()
    no_selector = asyncio.run(registry.execute("fetch_customer_data", "{}"))
    assert no_selector.status == "error"
    assert "at least one selector" in (no_selector.error or "")

    unknown_tool = asyncio.run(registry.execute("predict_weather", '{"city": "Lyon"}'))
    assert unknown_tool.status == "error"
    assert "Unknown tool: predict_weather" in (unknown_tool.error or "")

    malformed = asyncio.run(registry.execute("predict_churn", "not json at all"))
    assert malformed.status == "error"
    assert "invalid arguments" in (malformed.error or "")

    strict = _StrictFieldsService()
    strict.seed_customers([customer("CUST-000")])
    strict_registry = ToolRegistry(
        prediction_tools=FakePredictionTools(),
        data_service_factory=fake_service_factory(strict),
    )
    unknown_field = asyncio.run(
        strict_registry.execute(
            "fetch_customer_data", '{"region": "region-01", "fields": ["nope"]}'
        )
    )
    assert unknown_field.status == "error"
    assert "nope" in (unknown_field.error or "")


class _StrictFieldsService(InMemoryDataService):
    """Enforces the data-api unknown-field contract the shipped fake omits.

    ``contracts/data-api.md`` §3 says unknown ``fields`` names raise the
    application ``ValidationError``; the shipped in-memory fake silently
    projects them to ``None`` instead, so this wrapper restores the contract
    for the backend's error-path test.
    """

    async def search_customers(
        self,
        filters: CustomerFilters,
        fields: Sequence[str] | None = None,
        limit: int | None = None,
    ) -> list[CustomerRecord]:
        """Raise on unknown field names, then delegate."""
        known = set(CustomerRecord.model_fields)
        if fields and not set(fields) <= known:
            unknown = sorted(set(fields) - known)
            raise ApplicationValidationError(f"unknown field(s): {', '.join(unknown)}")
        return await super().search_customers(filters, fields=fields, limit=limit)


def test_prediction_tools_execute_with_domain_payloads() -> None:
    """The prediction executors return compact domain payloads."""
    registry = _registry(seeded_service([customer("CUST-000")]))
    churn = asyncio.run(
        registry.execute("predict_churn", '{"customer_ids": ["CUST-000", "CUST-001"]}')
    )
    assert churn.status == "ok"
    result = churn.result or {}
    assert result["scored"] == 2
    assert result["churned"] in {0, 1, 2}
    assert len(cast("list[JsonValue]", result["predictions"])) == 2

    fraud = asyncio.run(registry.execute("predict_fraud", '{"transaction_ids": [1001]}'))
    assert fraud.status == "ok"
    assert (fraud.result or {})["scored"] == 1


def test_tool_result_truncation_marks_the_cut() -> None:
    """Per-tool-result truncation at TOOL_RESULT_MAX_CHARS with the marker."""
    assert truncate_result("short", max_chars=100) == "short"
    long_content = "x" * 50
    truncated = truncate_result(long_content, max_chars=10)
    assert truncated == "x" * 10 + "\n" + TRUNCATION_MARKER

    registry = _registry(max_chars=60)
    execution = asyncio.run(
        registry.execute("predict_churn", '{"customer_ids": ["CUST-000", "CUST-001"]}')
    )
    assert execution.status == "ok"
    assert execution.llm_content.endswith(TRUNCATION_MARKER)


def test_fakes_satisfy_the_consumed_protocols() -> None:
    """Protocol conformance: the shipped fakes pin to the consumed contracts."""
    assert isinstance(FakePredictionTools(), PredictionTools)
    assert isinstance(ModulePredictionTools(), PredictionTools)
    assert isinstance(InMemoryDataService(), DataService)
