"""FastMCP streamable-HTTP entry point and protocol adapter."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Annotated, cast
from uuid import uuid4

from fastmcp import FastMCP
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import Field, SecretStr, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from common.errors import ErrorCode, RequestError, ServiceError
from common.logging import get_request_id
from common.settings import BaseSettings
from data_fetch_tool.client import DataFetchClient
from data_fetch_tool.field_allowlist import FIELD_ALLOWLIST, FILTER_ONLY_FIELDS
from data_fetch_tool.repository import DatabaseDataFetchClient, create_readonly_engine
from data_fetch_tool.schemas import (
    ENTITY_VALUES,
    FetchCustomerDataInput,
    FetchCustomerDataOutput,
    RegionChurnSummaryInput,
    RegionChurnSummaryOutput,
)

logger = logging.getLogger(__name__)
_REGION_ANALYSIS_ROW_LIMIT = 10

_EntityArgument = Annotated[
    str,
    Field(min_length=1, max_length=32, json_schema_extra={"enum": list(ENTITY_VALUES)}),
]


class ServiceSettings(BaseSettings):
    """Environment-backed service configuration; the DSN comes from a Secret."""

    database_readonly_url: SecretStr
    mcp_host: str = Field(min_length=1)
    mcp_port: int = Field(gt=0, le=65_535)
    max_fetch_rows: int = Field(ge=1, le=100)


def load_service_settings() -> ServiceSettings:
    """Build settings from Pydantic's configured environment sources."""
    return ServiceSettings()


def _tool_description() -> str:
    entity_fields = "; ".join(
        f"{entity}: {', '.join(aliases)}" for entity, aliases in FIELD_ALLOWLIST.items()
    )
    filter_only_fields = "; ".join(
        f"{entity}: {', '.join(aliases)}"
        for entity, aliases in FILTER_ONLY_FIELDS.items()
        if aliases
    )
    return (
        "Read one allowlisted entity by stable IDs or approved filters. Field aliases are "
        f"entity-specific: {entity_fields}. Filter-only aliases: {filter_only_fields}. "
        "For regional churn, first fetch customers with an exact region_id, then use the "
        "returned customer_id values to fetch or predict churn. Predictions do not support "
        "region_id. Region IDs are opaque values such as region-12-35, not names such as West."
    )


def _input_schema() -> dict[str, object]:
    schema: dict[str, object] = dict(FetchCustomerDataInput.model_json_schema())
    properties = cast(dict[str, object], schema["properties"])
    field_aliases = cast(dict[str, object], properties["field_aliases"])
    field_alias_branches = cast(list[object], field_aliases["anyOf"])
    field_alias_items = cast(
        dict[str, object], cast(dict[str, object], field_alias_branches[0])["items"]
    )
    field_alias_items.pop("enum", None)
    definitions = cast(dict[str, object], schema["$defs"])
    filter_input = cast(dict[str, object], definitions["FilterInput"])
    filter_properties = cast(dict[str, object], filter_input["properties"])
    cast(dict[str, object], filter_properties["field"]).pop("enum", None)
    sort_input = cast(dict[str, object], definitions["SortInput"])
    sort_properties = cast(dict[str, object], sort_input["properties"])
    cast(dict[str, object], sort_properties["field"]).pop("enum", None)
    definitions = cast(dict[str, object], schema.setdefault("$defs", {}))
    entity_constraints: list[dict[str, object]] = []
    for entity, fields in FIELD_ALLOWLIST.items():
        filter_fields = {**fields, **FILTER_ONLY_FIELDS.get(entity, {})}
        field_definition = f"{entity}_fields"
        definitions[field_definition] = {"type": "string", "enum": list(fields)}
        filter_definition = field_definition
        if set(filter_fields) != set(fields):
            filter_definition = f"{entity}_filter_fields"
            definitions[filter_definition] = {
                "type": "string",
                "enum": list(filter_fields),
            }
        entity_constraints.append(
            {
                "if": {"properties": {"entity": {"const": entity}}},
                "then": {
                    "properties": {
                        "field_aliases": {"items": {"$ref": f"#/$defs/{field_definition}"}},
                        "filters": {
                            "items": {
                                "properties": {"field": {"$ref": f"#/$defs/{filter_definition}"}}
                            }
                        },
                        "sort": {"properties": {"field": {"$ref": f"#/$defs/{field_definition}"}}},
                    }
                },
            }
        )
    schema["allOf"] = entity_constraints
    required = cast(list[object], schema.get("required", []))
    if "limit" in required:
        required.remove("limit")
    limit_schema = cast(dict[str, object], properties["limit"])
    limit_schema["default"] = 100
    return schema


def _decode_stringified_json(value: object) -> object:
    if not isinstance(value, str):
        return value
    if value == "null":
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _has_region_filter(filters: object) -> bool:
    if not isinstance(filters, list):
        return False
    return any(isinstance(item, dict) and item.get("field") == "region_id" for item in filters)


def create_server(client: DataFetchClient, max_fetch_rows: int) -> FastMCP:
    """Create a server with the single frozen read-only MCP tool."""
    if not 1 <= max_fetch_rows <= 100:
        raise ValueError("max_fetch_rows must be between 1 and 100.")
    server = FastMCP(name="Telco Data Fetch", mask_error_details=True)

    async def fetch_customer_data(
        *,
        entity: _EntityArgument,
        ids: object = None,
        field_aliases: object = None,
        filters: object = None,
        sort: object = None,
        limit: object = 100,
        cursor: object = None,
    ) -> ToolResult:
        """Return only typed fields from one allowlisted entity."""
        try:
            normalized_filters = _decode_stringified_json(filters)
            if isinstance(limit, str):
                normalized_limit = int(limit)
            elif isinstance(limit, int) and not isinstance(limit, bool):
                normalized_limit = limit
            else:
                normalized_limit = 100
            if entity == "customers" and _has_region_filter(normalized_filters):
                normalized_limit = min(normalized_limit, _REGION_ANALYSIS_ROW_LIMIT)
            normalized_cursor = None if cursor == "null" else cursor
            request = FetchCustomerDataInput(
                entity=entity,
                ids=_decode_stringified_json(ids),
                field_aliases=_decode_stringified_json(field_aliases),
                filters=normalized_filters,
                sort=_decode_stringified_json(sort),
                limit=normalized_limit,
                cursor=normalized_cursor,
            )
        except ValidationError as exc:
            return _validation_error_result(exc)

        try:
            response = await client.fetch_customer_data(request)
        except ServiceError as exc:
            return _service_error_result(exc)
        except Exception as exc:
            logger.exception("Unexpected data-fetch failure")
            failure = RequestError(
                ErrorCode.DATABASE_UNAVAILABLE,
                "The data store is temporarily unavailable.",
                retryable=False,
            )
            return _service_error_result(failure, cause=exc)

        wire_response = response.to_wire()
        return ToolResult(
            content=json.dumps(wire_response, separators=(",", ":")),
            structured_content=wire_response,
        )

    server.add_tool(
        FunctionTool(
            name="fetch_customer_data",
            description=_tool_description(),
            fn=fetch_customer_data,
            parameters=_input_schema(),
            output_schema=FetchCustomerDataOutput.model_json_schema(),
            return_type=ToolResult,
            annotations={
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
            run_in_thread=False,
        )
    )

    async def summarize_region_churn(
        *,
        region_id: object,
        scoring_run_id: object,
    ) -> ToolResult:
        """Return a deterministic joined regional churn summary."""
        try:
            request = RegionChurnSummaryInput(
                region_id=region_id,
                scoring_run_id=scoring_run_id,
            )
        except ValidationError as exc:
            return _validation_error_result(exc)

        try:
            response = await client.summarize_region_churn(request)
        except ServiceError as exc:
            return _service_error_result(exc)
        except Exception as exc:
            logger.exception("Unexpected regional churn summary failure")
            failure = RequestError(
                ErrorCode.DATABASE_UNAVAILABLE,
                "The data store is temporarily unavailable.",
                retryable=False,
            )
            return _service_error_result(failure, cause=exc)

        wire_response = response.to_wire()
        return ToolResult(
            content=json.dumps(wire_response, separators=(",", ":")),
            structured_content=wire_response,
        )

    server.add_tool(
        FunctionTool(
            name="summarize_region_churn",
            description=(
                "Return deterministic raw churn class counts, total dollar weight, and top "
                "customers for one exact region_id and scoring_run_id."
            ),
            fn=summarize_region_churn,
            parameters=RegionChurnSummaryInput.model_json_schema(),
            output_schema=RegionChurnSummaryOutput.model_json_schema(),
            return_type=ToolResult,
            annotations={
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
            run_in_thread=False,
        )
    )
    return server


def _validation_error_result(error: ValidationError) -> ToolResult:
    locations = {str(location) for detail in error.errors() for location in detail.get("loc", ())}
    if "entity" in locations:
        code = ErrorCode.INVALID_ENTITY
        message = "Entity is not supported."
    elif "field_aliases" in locations:
        code = ErrorCode.INVALID_FIELD
        message = "Field aliases are invalid or exceed the configured bound."
    elif locations.intersection({"ids", "filters", "limit", "cursor"}):
        code = ErrorCode.RESULT_LIMIT_EXCEEDED
        message = "A request value exceeds its configured bound."
    else:
        code = ErrorCode.INVALID_FILTER
        message = "The request does not match the supported filter schema."
    return _service_error_result(RequestError(code, message))


def _service_error_result(error: ServiceError, *, cause: Exception | None = None) -> ToolResult:
    if cause is not None:
        logger.debug("Safe data-fetch error returned", extra={"error_code": error.code.value})
    request_id = get_request_id() or f"req_{uuid4().hex}"
    payload = error.to_mcp_payload(request_id).to_wire()
    return ToolResult(
        content=error.message,
        structured_content=payload,
        is_error=True,
    )


async def _serve(settings: ServiceSettings) -> None:
    engine = create_readonly_engine(settings.database_readonly_url)
    sessions: async_sessionmaker[AsyncSession] = async_sessionmaker(
        engine,
        expire_on_commit=False,
        autoflush=False,
    )
    client = DatabaseDataFetchClient(sessions, settings.max_fetch_rows)
    server = create_server(client, settings.max_fetch_rows)
    try:
        await server.run_async(
            transport="http",
            host=settings.mcp_host,
            port=settings.mcp_port,
        )
    finally:
        await engine.dispose()


def main() -> None:
    """Load required settings, then run the MCP streamable-HTTP service."""
    settings = load_service_settings()
    asyncio.run(_serve(settings))


if __name__ == "__main__":
    main()
