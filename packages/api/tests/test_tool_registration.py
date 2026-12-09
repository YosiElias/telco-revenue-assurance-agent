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
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from _support import customer, seeded_service

from api.agent.context import TRUNCATION_MARKER, truncate_result
from api.agent.tools import REGION_CODES, ResultStore, ToolRegistry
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


def test_provider_quirk_argument_shapes_are_normalized() -> None:
    """ogx-agent-api §3 quirks: "null" strings and stringified arrays coerce.

    Quantized models behind OGX emit the literal string "null" for every
    optional parameter they mean to leave unset, a bare string where a list
    is expected, and a JSON array serialized as a string — all recorded live
    against llama-3-3-70b-instruct-w8a8 (the first payload below is
    byte-identical to the probe that stalled the open-ended region question;
    the fields payload is byte-identical to the explicit-id turn that burned
    three iterations in session f7176b6f before the tool_choice nudge saved
    it). Normalization runs at the single execution point before validation;
    malformed JSON and genuinely invalid values still fail as error results.
    """
    service = seeded_service(
        [customer("CUST-000", churn=0), customer("CUST-001", region="region-07", churn=1)]
    )
    registry = _registry(service)

    # The exact observed payload: every unset optional parameter is the
    # string "null", churn_label arrives as the string "1".
    observed = asyncio.run(
        registry.execute(
            "fetch_customer_data",
            '{"customer_ids": "null", "region": "null", "plan_type": "null", '
            '"churn_label": "1", "table": "customers", "fields": "null"}',
        )
    )
    assert observed.status == "ok"
    assert observed.arguments == {"churn_label": 1, "table": "customers"}
    assert (observed.result or {})["row_count"] == 1  # the churn_label=1 selector matched

    # A bare string for a list-typed parameter becomes a one-element list.
    bare = asyncio.run(registry.execute("fetch_customer_data", '{"customer_ids": "CUST-000"}'))
    assert bare.status == "ok"
    assert bare.arguments == {"customer_ids": ["CUST-000"], "table": "customers"}
    assert (bare.result or {})["row_count"] == 1

    # The exact observed stringified-array payload (session f7176b6f): fields
    # arrives as a JSON array serialized as a string; the dispatcher decodes
    # it to the array itself instead of wrapping the whole JSON text as a
    # one-element "field name".
    stringified_array = asyncio.run(
        registry.execute(
            "fetch_customer_data",
            '{"customer_ids": ["CUST-000"], "table": "customers", '
            '"fields": "[\\"region\\", \\"plan_type\\", \\"dollar_weight\\"]"}',
        )
    )
    assert stringified_array.status == "ok"
    assert stringified_array.arguments == {
        "customer_ids": ["CUST-000"],
        "table": "customers",
        "fields": ["region", "plan_type", "dollar_weight"],
    }
    preview = cast("list[JsonValue]", (stringified_array.result or {})["preview"])
    assert preview and set(cast("dict[str, JsonValue]", preview[0])) == {
        "region",
        "plan_type",
        "dollar_weight",
    }

    # The same quirk on an int list: predict_fraud transaction_ids.
    stringified_ints = asyncio.run(
        registry.execute("predict_fraud", '{"transaction_ids": "[101,102]"}')
    )
    assert stringified_ints.status == "ok"
    assert stringified_ints.arguments == {"transaction_ids": [101, 102]}

    # A double-encoded bare string (a JSON string wrapping the value)
    # unwraps to the decoded one-element list.
    double_encoded = asyncio.run(
        registry.execute("fetch_customer_data", '{"customer_ids": "\\"CUST-000\\""}')
    )
    assert double_encoded.status == "ok"
    assert double_encoded.arguments == {"customer_ids": ["CUST-000"], "table": "customers"}

    # The quirk is case-insensitive ("NULL" is the same unset marker).
    upper = asyncio.run(
        registry.execute("fetch_customer_data", '{"customer_ids": "NULL", "region": "region-01"}')
    )
    assert upper.status == "ok"
    assert upper.arguments == {"region": "region-01", "table": "customers"}

    # Malformed JSON and genuinely invalid values still become error results.
    malformed = asyncio.run(registry.execute("predict_churn", "not json at all"))
    assert malformed.status == "error"
    assert "invalid arguments" in (malformed.error or "")
    invalid_value = asyncio.run(registry.execute("fetch_customer_data", '{"churn_label": "abc"}'))
    assert invalid_value.status == "error"
    assert "churn_label" in (invalid_value.error or "")


def test_fetch_tool_descriptions_carry_the_store_vocabulary() -> None:
    """The LLM-facing fetch schema documents the store's real vocabulary.

    The shipped Field examples ("region-07", "Postpaid") were fabricated
    relative to the store — the model copied them verbatim into region
    filters and guessed field names, stalling the open-ended region question
    (live-diagnosed at Helm revision 6). The descriptions now enumerate the
    store's region codes, its lowercase plan types, and the whitelisted field
    names straight from the record models — the same single source of truth
    as the store's whitelist — so a wrong first call has nothing fabricated
    to copy. The wire shape stays untouched: descriptions only.
    """
    registry = _registry()
    functions = {
        cast("dict[str, Any]", tool["function"])["name"]: cast("dict[str, Any]", tool["function"])
        for tool in registry.openai_tools()
    }
    fetch_parameters = cast("dict[str, Any]", functions["fetch_customer_data"]["parameters"])
    properties = cast("dict[str, Any]", fetch_parameters["properties"])

    # The wire shape is untouched: same properties, same required set.
    assert set(properties) == {
        "customer_ids",
        "region",
        "plan_type",
        "churn_label",
        "table",
        "fields",
    }
    assert not cast("list[JsonValue]", fetch_parameters.get("required", []))

    region_description = str(cast("dict[str, Any]", properties["region"])["description"])
    plan_type_description = str(cast("dict[str, Any]", properties["plan_type"])["description"])
    fields_description = str(cast("dict[str, Any]", properties["fields"])["description"])

    # Region: every real grid code, closed vocabulary.
    for code in REGION_CODES:
        assert code in region_description
    # Plan type: the real lowercase store values.
    assert "prepaid" in plan_type_description
    assert "postpaid" in plan_type_description
    # Fields: the whitelisted names, including the store's PascalCase churn
    # field (the most-confused guess live: "churn_risk", "churn_label").
    assert "Churn" in fields_description
    assert "region" in fields_description
    assert "dollar_weight" in fields_description

    # Regression pin: no fabricated example value survives anywhere in the
    # LLM-facing tool list (descriptions or parameter schemas).
    for function in functions.values():
        scanned = str(function.get("description", "")) + json.dumps(
            cast("dict[str, Any]", function["parameters"])
        )
        assert "region-07" not in scanned
        assert "Postpaid" not in scanned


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
