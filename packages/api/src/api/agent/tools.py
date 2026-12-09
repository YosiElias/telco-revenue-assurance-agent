"""The agent tool registry: exactly four tools, one execution point.

``predict_churn``, ``predict_fraud`` and ``predict_qoe`` come from
``packages/predictions`` (consumed through its public ``PredictionTools``
protocol); ``fetch_customer_data`` is built over ``packages/data`` fetches
per ``contracts/data-api.md`` §5. The registry builds the OpenAI
function-format tool list once from Pydantic args models (no runtime
discovery), validates every call at the single execution point
(:meth:`ToolRegistry.execute` — json parsing inside the validation try,
provider-quirk argument normalization before validation, fail-closed
allowlist, unknown tools answered with an error result), and
bounds bulky fetch results with the lightweight-reference protocol: the LLM
receives a compact reference while the full payload sits in a bounded,
TTL-d in-process store retrievable by ``result_id``.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from types import UnionType
from typing import Annotated, Literal, Union, cast, get_args, get_origin
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator
from pydantic import ValidationError as PydanticValidationError

from api.agent.context import truncate_result
from api.agent.llm_client import WireTool
from api.schemas import JsonValue
from common.clock import Clock, SystemClock
from common.errors import ValidationError
from common.models import BaseModel as ContractModel
from data import CustomerFilters, CustomerRecord, DataService, TransactionRecord
from predictions import PredictionTools

#: A JSON object exchanged with the model and stored by result id.
JsonObject = dict[str, JsonValue]

#: Internal tuning constants (not deployment configuration).
TOOL_PREVIEW_ROWS = 10
TOOL_EXECUTION_TIMEOUT_SECONDS = 120.0
RESULT_STORE_TTL_SECONDS = 900.0
RESULT_STORE_MAX_ENTRIES = 32
FETCH_CUSTOMER_CHUNK = 500

#: The store's region vocabulary for generator version 2: the 3x3 grid codes
#: of datagen's RegionGrid (``packages/datagen/src/datagen/geo.py`` — latitude
#: bands S/C/N x longitude bands W/C/E; only the band EDGES are
#: data-dependent). Live-verified via ``SELECT DISTINCT region`` on the seeded
#: store. It must move with the generator: if RegionGrid's band names ever
#: change, this tuple changes with them — the LLM-facing region description is
#: built from it, so a fabricated example value is never the only guidance the
#: model has (enumerating from the database at schema-build time was rejected:
#: it would couple schema construction to store state).
REGION_CODES: tuple[str, ...] = ("CC", "CE", "CW", "NC", "NE", "NW", "SC", "SE", "SW")

#: A provider of one ``DataService`` per unit of work (the app wires the real
#: engine-backed factory; tests and the fake app yield the in-memory fake).
DataServiceFactory = Callable[[], AbstractAsyncContextManager[DataService]]

ToolExecutor = Callable[..., Awaitable[JsonObject]]
ToolStatus = Literal["ok", "error"]


# -- tool argument models ---------------------------------------------------------


class PredictChurnArgs(ContractModel):
    """Arguments for ``predict_churn`` (contracts/prediction-tools-api.md §2)."""

    customer_ids: list[str] = Field(description="Customer ids to score for churn risk.")


class PredictFraudArgs(ContractModel):
    """Arguments for ``predict_fraud`` (contracts/prediction-tools-api.md §2)."""

    transaction_ids: list[int] = Field(
        description="Transaction ids (the transactions table identity)."
    )


class PredictQoeArgs(ContractModel):
    """Arguments for ``predict_qoe`` (contracts/prediction-tools-api.md §2)."""

    customer_ids: list[str] = Field(description="Customer ids to score for quality of experience.")


class FetchCustomerDataArgs(ContractModel):
    """Arguments for ``fetch_customer_data`` (contracts/data-api.md §5)."""

    customer_ids: list[str] | None = Field(default=None, description="Customer ids to fetch.")
    region: str | None = Field(
        default=None,
        description=f"Region filter (one of {', '.join(REGION_CODES)}).",
    )
    plan_type: str | None = Field(
        default=None, description="Plan type filter (e.g. prepaid, postpaid)."
    )
    churn_label: int | None = Field(
        default=None, description="Latest-cycle churn label filter: 0 or 1."
    )
    table: Literal["customers", "transactions"] = Field(
        default="customers", description="Which table to fetch."
    )
    fields: list[str] | None = Field(
        default=None,
        description=(
            "Optional projection onto whitelisted record field names. "
            f"customers fields: {', '.join(CustomerRecord.model_fields)}. "
            f"transactions fields: {', '.join(TransactionRecord.model_fields)}."
        ),
    )

    @model_validator(mode="after")
    def _require_selector(self) -> FetchCustomerDataArgs:
        """At least one selector must be present (the contract's validation rule)."""
        selectors = (self.customer_ids, self.region, self.plan_type, self.churn_label is not None)
        if not any(selectors):
            raise ValueError(
                "at least one selector is required: customer_ids, region, plan_type or churn_label"
            )
        return self


@dataclass(frozen=True)
class ToolSpec:
    """One registered tool: its wire identity and its execution point."""

    name: str
    description: str
    args_model: type[BaseModel]
    execute: ToolExecutor


@dataclass(frozen=True)
class ToolExecution:
    """The outcome of one tool call — failures are data, never exceptions."""

    tool_name: str
    arguments: dict[str, JsonValue]
    status: ToolStatus
    duration_ms: int
    error: str | None
    result: JsonObject | None
    llm_content: str


class ResultStore:
    """Bounded, TTL-d in-process store for full fetch payloads."""

    def __init__(
        self,
        *,
        clock: Clock,
        ttl_seconds: float = RESULT_STORE_TTL_SECONDS,
        max_entries: int = RESULT_STORE_MAX_ENTRIES,
    ) -> None:
        """Capture the clock, TTL and bound (tests mock the clock)."""
        self._clock = clock
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._entries: OrderedDict[str, tuple[JsonObject, float]] = OrderedDict()

    def put(self, payload: JsonObject) -> str:
        """Store a payload and return its result_id (evicting overflow)."""
        result_id = str(uuid4())
        now = self._clock.now().timestamp()
        self._entries[result_id] = (payload, now + self._ttl_seconds)
        self._entries.move_to_end(result_id)
        self._evict_expired(now)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        return result_id

    def get(self, result_id: str) -> JsonObject | None:
        """Return the payload for a result id, or None on a miss/expiry."""
        entry = self._entries.get(result_id)
        if entry is None:
            return None
        payload, expires_at = entry
        if self._clock.now().timestamp() >= expires_at:
            del self._entries[result_id]
            return None
        self._entries.move_to_end(result_id)
        return payload

    def _evict_expired(self, now: float) -> None:
        """Drop entries past their TTL (LRU order: oldest first)."""
        while self._entries:
            _, (_, expires_at) = next(iter(self._entries.items()))
            if expires_at > now:
                break
            self._entries.popitem(last=False)


class ToolRegistry:
    """The static four-tool registry and the single execution point."""

    def __init__(
        self,
        *,
        prediction_tools: PredictionTools,
        data_service_factory: DataServiceFactory,
        result_store: ResultStore | None = None,
        clock: Clock | None = None,
        max_rows: int = 5000,
        max_chars: int = 8000,
        execution_timeout_seconds: float = TOOL_EXECUTION_TIMEOUT_SECONDS,
    ) -> None:
        """Capture the tool backends and bounding knobs."""
        self._prediction_tools = prediction_tools
        self._data_service_factory = data_service_factory
        self._results = (
            result_store
            if result_store is not None
            else ResultStore(clock=clock if clock is not None else SystemClock())
        )
        self._max_rows = max_rows
        self._max_chars = max_chars
        self._execution_timeout = execution_timeout_seconds
        self._openai_tools: list[WireTool] | None = None
        self._specs: dict[str, ToolSpec] = {}
        self._register_tools()

    # -- registry surface --------------------------------------------------------

    def openai_tools(self) -> list[WireTool]:
        """Return the OpenAI function-format tool list, built once (immutable)."""
        if self._openai_tools is None:
            self._openai_tools = [
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": _wire_schema(spec.args_model),
                    },
                }
                for spec in self._specs.values()
            ]
        return self._openai_tools

    def is_registered(self, name: str) -> bool:
        """Return True when ``name`` is one of the four registered tools."""
        return name in self._specs

    def registered_names(self) -> tuple[str, ...]:
        """Return the registered tool names in registration order."""
        return tuple(self._specs)

    @property
    def result_store(self) -> ResultStore:
        """The lightweight-reference store (exposed for retrieval by result_id)."""
        return self._results

    # -- the single execution point ------------------------------------------------

    async def execute(self, name: str, arguments_json: str) -> ToolExecution:
        """Validate and run one tool call; every failure becomes data.

        Malformed JSON arguments, unknown tool names and argument validation
        failures return an error result the model can recover from; upstream
        availability failures (``UpstreamUnavailableError``) propagate so the
        route maps them to the 503 envelope. LLM-emitted arguments are first
        normalized for the provider quirks recorded in
        ``contracts/ogx-agent-api.md`` §3 (the string "null" for an unset
        optional parameter; a bare string or a JSON array serialized as a
        string for a list-typed parameter).
        """
        started = time.monotonic()
        spec = self._specs.get(name)
        arguments: dict[str, JsonValue] = {}
        if spec is None:
            return self._error_execution(name, arguments, f"Unknown tool: {name}", started)
        try:
            raw_arguments = json.loads(arguments_json)
            parsed = spec.args_model.model_validate(
                _normalize_tool_arguments(raw_arguments, spec.args_model)
            )
            arguments = parsed.model_dump(exclude_none=True)
        except PydanticValidationError as exc:
            summary = _validation_summary(exc)
            return self._error_execution(name, arguments, summary, started)
        except json.JSONDecodeError as exc:
            summary = f"invalid arguments for arguments: Invalid JSON: {exc.msg}"
            return self._error_execution(name, arguments, summary, started)
        try:
            result = await asyncio.wait_for(spec.execute(parsed), timeout=self._execution_timeout)
        except TimeoutError:
            return self._error_execution(
                name,
                arguments,
                f"tool execution timed out after {self._execution_timeout}s",
                started,
            )
        except ValidationError as exc:
            return self._error_execution(name, arguments, str(exc), started)
        duration_ms = _elapsed_ms(started)
        content = truncate_result(
            json.dumps(result, separators=(",", ":")), max_chars=self._max_chars
        )
        return ToolExecution(
            tool_name=name,
            arguments=arguments,
            status="ok",
            duration_ms=duration_ms,
            error=None,
            result=result,
            llm_content=content,
        )

    def _error_execution(
        self, name: str, arguments: dict[str, JsonValue], summary: str, started: float
    ) -> ToolExecution:
        """Build the error-result execution (``{"error": ...}`` content for the model)."""
        error_payload: JsonObject = {"error": summary}
        content = truncate_result(
            json.dumps(error_payload, separators=(",", ":")), max_chars=self._max_chars
        )
        return ToolExecution(
            tool_name=name,
            arguments=arguments,
            status="error",
            duration_ms=_elapsed_ms(started),
            error=summary,
            result=error_payload,
            llm_content=content,
        )

    # -- registration (exactly four tools, contract order) --------------------------

    def _register_tools(self) -> None:
        """Register the four tools; no runtime discovery anywhere."""
        specs = (
            ToolSpec(
                name="predict_churn",
                description=(
                    "Predict churn risk for the given customers on their latest billing cycle."
                ),
                args_model=PredictChurnArgs,
                execute=self._predict_churn,
            ),
            ToolSpec(
                name="predict_fraud",
                description="Predict fraud risk for the given transactions.",
                args_model=PredictFraudArgs,
                execute=self._predict_fraud,
            ),
            ToolSpec(
                name="predict_qoe",
                description=(
                    "Predict quality of experience (QoE) for the given customers at their location."
                ),
                args_model=PredictQoeArgs,
                execute=self._predict_qoe,
            ),
            ToolSpec(
                name="fetch_customer_data",
                description=(
                    "Fetch customer or transaction records with structured filters. Returns a "
                    "compact reference (result_id, row count, preview); the full payload is "
                    "retrievable by result_id."
                ),
                args_model=FetchCustomerDataArgs,
                execute=self._fetch_customer_data,
            ),
        )
        for spec in specs:
            self._specs[spec.name] = spec

    # -- prediction executors -------------------------------------------------------

    async def _predict_churn(self, args: PredictChurnArgs) -> JsonObject:
        """Run the churn tool and build its compact domain payload."""
        results = await self._prediction_tools.predict_churn(args.customer_ids)
        return {
            "scored": len(results),
            "churned": sum(1 for item in results if item.label == "Will Churn"),
            "predictions": [
                {
                    "customer_id": item.customer_id,
                    "status": item.status,
                    "label": item.label,
                    "churn_probability": item.churn_probability,
                    "error": item.error,
                }
                for item in results
            ],
        }

    async def _predict_fraud(self, args: PredictFraudArgs) -> JsonObject:
        """Run the fraud tool and build its compact domain payload."""
        results = await self._prediction_tools.predict_fraud(args.transaction_ids)
        return {
            "scored": len(results),
            "fraud": sum(1 for item in results if item.label == "Fraud"),
            "predictions": [
                {
                    "transaction_id": item.transaction_id,
                    "customer_id": item.customer_id,
                    "status": item.status,
                    "label": item.label,
                    "fraud_probability": item.fraud_probability,
                    "error": item.error,
                }
                for item in results
            ],
        }

    async def _predict_qoe(self, args: PredictQoeArgs) -> JsonObject:
        """Run the QoE tool and build its compact domain payload."""
        results = await self._prediction_tools.predict_qoe(args.customer_ids)
        return {
            "scored": len(results),
            "predictions": [
                {
                    "customer_id": item.customer_id,
                    "status": item.status,
                    "qoe": item.qoe,
                    "error": item.error,
                }
                for item in results
            ],
        }

    # -- the fetch executor (lightweight-reference protocol) --------------------------

    async def _fetch_customer_data(self, args: FetchCustomerDataArgs) -> JsonObject:
        """Fetch rows bounded by the row cap; return the compact reference."""
        fields = list(args.fields) if args.fields is not None else None
        filters = CustomerFilters(
            customer_ids=list(args.customer_ids) if args.customer_ids is not None else None,
            region=args.region,
            plan_type=args.plan_type,
            churn_label=args.churn_label,
        )
        if args.table == "customers":
            rows = await self._search_customers(filters, fields)
            row_dicts: list[JsonValue] = [_row_dict(row) for row in rows]
            truncated = len(rows) >= self._max_rows
        else:
            row_dicts, truncated = await self._fetch_transactions(filters, fields)
        result_id = self._results.put(
            {
                "table": args.table,
                "rows": row_dicts,
                "truncated": truncated,
                "row_count": len(row_dicts),
            }
        )
        preview = row_dicts[:TOOL_PREVIEW_ROWS]
        return {
            "result_id": result_id,
            "status": "ok",
            "table": args.table,
            "row_count": len(row_dicts),
            "truncated": truncated,
            "preview": preview,
            "message": _reference_message(len(row_dicts), len(preview), truncated),
        }

    async def _search_customers(
        self, filters: CustomerFilters, fields: Sequence[str] | None
    ) -> list[CustomerRecord]:
        """Search customers under the row cap (one service unit of work)."""
        async with self._data_service_factory() as service:
            return await service.search_customers(filters, fields=fields, limit=self._max_rows)

    async def _fetch_transactions(
        self, filters: CustomerFilters, fields: Sequence[str] | None
    ) -> tuple[list[JsonValue], bool]:
        """Fetch the selected customers' transactions, capped at the row limit."""
        customer_rows = await self._search_customers(filters, ["CustomerID"])
        customer_ids = list(
            dict.fromkeys(row.CustomerID for row in customer_rows if row.CustomerID)
        )
        rows: list[TransactionRecord] = []
        truncated = len(customer_rows) >= self._max_rows
        for chunk in _chunks(customer_ids, FETCH_CUSTOMER_CHUNK):
            if len(rows) >= self._max_rows:
                truncated = True
                break
            async with self._data_service_factory() as service:
                batch = await service.fetch_transactions_by_customer(chunk, fields=fields)
            rows.extend(batch)
            if len(rows) >= self._max_rows:
                truncated = True
                rows = rows[: self._max_rows]
                break
        return [_row_dict(row) for row in rows], truncated


# -- helpers ------------------------------------------------------------------------


def _wire_schema(args_model: type[BaseModel]) -> dict[str, JsonValue]:
    """Return the OpenAI function parameters schema for an args model."""
    schema = cast("dict[str, JsonValue]", args_model.model_json_schema())
    schema.pop("title", None)
    return schema


def _row_dict(record: CustomerRecord | TransactionRecord) -> JsonObject:
    """Return a fetched row as a JSON dict of its fetched fields."""
    return cast("JsonObject", record.model_dump(mode="json", exclude_none=True))


def _reference_message(row_count: int, preview_count: int, truncated: bool) -> str:
    """Return the compact reference's message; the exact marker when capped."""
    if truncated:
        return (
            f"[Result truncated due to size] {row_count} rows matched, showing the first "
            f"{preview_count}; the full payload is retrievable by result_id."
        )
    return f"{row_count} rows matched; the full payload is retrievable by result_id."


def _validation_summary(exc: PydanticValidationError) -> str:
    """Return a compact summary of an argument-validation failure."""
    errors = exc.errors()
    if not errors:
        return "invalid tool arguments"
    first = errors[0]
    location = ".".join(str(part) for part in first.get("loc", ()))
    return f"invalid arguments for {location or 'arguments'}: {first.get('msg', 'invalid value')}"


def _normalize_tool_arguments(arguments: object, args_model: type[BaseModel]) -> object:
    """Normalize provider-quirk argument shapes before strict validation.

    OGX fronts arbitrary models, and quantized chat models have been observed
    emitting the literal string ``"null"`` for every optional parameter they
    mean to leave unset, a bare string where a list parameter is expected, and
    a JSON array serialized as a string (the quirks recorded in
    ``contracts/ogx-agent-api.md`` §3). All three shapes become what the model
    meant before pydantic sees them; malformed JSON and genuinely invalid
    values fail exactly as before. Scoped to tool arguments only — the strict
    ``extra="forbid"`` HTTP surface keeps its no-coercion policy.
    """
    if not isinstance(arguments, dict):
        return arguments
    fields = args_model.model_fields
    normalized: dict[str, JsonValue] = {}
    for key, value in arguments.items():
        if isinstance(value, str) and value.lower() == "null":
            normalized[key] = None
        elif isinstance(value, str) and key in fields and _accepts_list(fields[key].annotation):
            normalized[key] = _decode_string_list(value)
        else:
            normalized[key] = value
    return normalized


def _decode_string_list(value: str) -> JsonValue:
    """Repair a string emitted where a list-typed parameter is expected.

    The value is decoded as JSON first: a stringified array (vLLM documents
    this as a known Llama parser issue — "generating an array serialized as
    string instead of an array") becomes the array itself, and a JSON string
    (a double-encoded bare value) unwraps to a one-element list around the
    decoded value. A bare string that is not valid JSON, or valid JSON of
    another type, keeps the one-element-list fallback around the original
    string.
    """
    try:
        decoded: JsonValue = json.loads(value)
    except json.JSONDecodeError:
        return [value]
    if isinstance(decoded, list):
        return decoded
    if isinstance(decoded, str):
        return [decoded]
    return [value]


def _accepts_list(annotation: object) -> bool:
    """Return True when a field annotation accepts a list value.

    Unwraps ``Annotated`` and optional (``X | None``) layers, so ``list[str]``
    and ``list[str] | None`` both count; a genuine union of alternatives
    (``list[str] | list[int]``) does not.
    """
    origin = get_origin(annotation)
    if origin is Annotated:
        return _accepts_list(get_args(annotation)[0])
    if origin is Union or origin is UnionType:
        required = [arg for arg in get_args(annotation) if arg is not type(None)]
        return len(required) == 1 and _accepts_list(required[0])
    return origin is list


def _elapsed_ms(started: float) -> int:
    """Wall-clock milliseconds since ``started`` (monotonic)."""
    return int((time.monotonic() - started) * 1000)


def _chunks(items: Sequence[str], size: int) -> list[list[str]]:
    """Split a sequence into bounded chunks."""
    return [list(items[index : index + size]) for index in range(0, len(items), size)]
