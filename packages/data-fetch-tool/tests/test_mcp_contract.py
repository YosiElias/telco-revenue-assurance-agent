"""Contract checks for the frozen data-fetch MCP surface."""

import json
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest
from data_fetch_tool import (
    DataFetchClient,
    FetchCustomerDataInput,
    FetchCustomerDataOutput,
    FetchRecord,
    RegionChurnSummaryOutput,
)
from data_fetch_tool.fake import InMemoryDataFetchClient
from data_fetch_tool.field_allowlist import FIELD_ALLOWLIST, FILTER_ONLY_FIELDS
from data_fetch_tool.main import create_server
from data_fetch_tool.repository import DatabaseDataFetchClient
from fastmcp import Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

_MCP_CONTRACT = json.loads(Path("contracts/data-fetch-mcp.json").read_text(encoding="utf-8"))


def _customer(
    customer_id: str, dollar_weight: float, region_id: str = "region-12-35"
) -> FetchRecord:
    return FetchRecord(
        entity="customers",
        record_id=customer_id,
        attributes={
            "customer_id": customer_id,
            "plan_type": "mobile",
            "dollar_weight": dollar_weight,
            "region_id": region_id,
        },
    )


def _prediction(customer_id: str, class_id: int, dollar_weight: float) -> FetchRecord:
    return FetchRecord(
        entity="predictions",
        record_id=f"prediction-{customer_id}",
        attributes={
            "prediction_id": f"prediction-{customer_id}",
            "scoring_run_id": "e1462aa5-5f14-4e6d-80cc-aa145b5d44bf",
            "model_type": "churn",
            "customer_id": customer_id,
            "class_id": class_id,
            "dollar_weight": dollar_weight,
        },
    )


def test_real_and_fake_implement_the_consumer_protocol() -> None:
    fake: DataFetchClient = InMemoryDataFetchClient(records=[])
    real: DataFetchClient = DatabaseDataFetchClient(
        cast(async_sessionmaker[AsyncSession], object()),
        max_fetch_rows=10,
    )

    assert isinstance(fake, DataFetchClient)
    assert isinstance(real, DataFetchClient)


@pytest.mark.asyncio
async def test_mcp_exposes_only_frozen_tool_and_returns_bounded_records() -> None:
    expected_tool = "fetch_customer_data"
    records = [_customer("customer-1", 40.5), _customer("customer-2", 92.25)]
    server = create_server(InMemoryDataFetchClient(records), max_fetch_rows=1)

    async with Client(server) as client:
        tools = await client.list_tools()
        result = await client.call_tool(
            expected_tool,
            {
                "entity": "customers",
                "ids": ["customer-1", "customer-2"],
                "field_aliases": ["customer_id", "dollar_weight"],
                "limit": 1,
            },
        )

    assert {tool.name for tool in tools} == {"fetch_customer_data", "summarize_region_churn"}
    assert result.is_error is not True
    assert isinstance(result.structured_content, dict)
    payload = cast(dict[str, object], result.structured_content)
    output = FetchCustomerDataOutput.model_validate(payload)
    assert output.records == [
        FetchRecord(
            entity="customers",
            record_id="customer-1",
            attributes={"customer_id": "customer-1", "dollar_weight": 40.5},
        )
    ]
    assert output.next_cursor is not None


@pytest.mark.asyncio
async def test_region_filter_and_model_facing_schema_are_explicit() -> None:
    records = [
        _customer("customer-1", 40.5, "region-12-35"),
        _customer("customer-2", 20.25, "region-99-99"),
    ]
    server = create_server(InMemoryDataFetchClient(records), max_fetch_rows=100)

    async with Client(server) as client:
        tools = await client.list_tools()
        result = await client.call_tool(
            "fetch_customer_data",
            {
                "entity": "customers",
                "field_aliases": ["customer_id", "region_id", "dollar_weight"],
                "filters": [{"field": "region_id", "operator": "eq", "value": "region-12-35"}],
                "sort": {"field": "dollar_weight", "direction": "desc"},
                "limit": 100,
            },
            raise_on_error=False,
        )
        invalid = await client.call_tool(
            "fetch_customer_data",
            {
                "entity": "predictions",
                "field_aliases": ["region_id"],
                "filters": [{"field": "region_id", "operator": "eq", "value": "region-12-35"}],
                "limit": 100,
            },
            raise_on_error=False,
        )

    serialized_schema = json.dumps(tools[0].model_dump(exclude_none=True))
    input_schema = tools[0].input_schema
    assert tools[0].description is not None
    assert "Predictions do not support region_id" in tools[0].description
    assert "customers: customer_id, plan_type, dollar_weight, region_id" in tools[0].description
    assert "region_id is valid for customers and qoe_samples" in serialized_schema
    assert isinstance(input_schema.get("allOf"), list)
    assert "limit" not in input_schema["required"]
    assert input_schema["properties"]["limit"]["default"] == 100
    constraints = {
        item["if"]["properties"]["entity"]["const"]: item["then"]["properties"]
        for item in input_schema["allOf"]
    }
    assert set(constraints) == set(FIELD_ALLOWLIST)
    for entity, fields in FIELD_ALLOWLIST.items():
        expected_fields = list(fields)
        expected_filter_fields = list({**fields, **FILTER_ONLY_FIELDS.get(entity, {})})
        entity_constraints = constraints[entity]
        assert entity_constraints["field_aliases"]["items"]["enum"] == expected_fields
        assert entity_constraints["filters"]["items"]["properties"]["field"]["enum"] == (
            expected_filter_fields
        )
        assert entity_constraints["sort"]["properties"]["field"]["enum"] == expected_fields
    assert result.is_error is not True
    output = FetchCustomerDataOutput.model_validate(result.structured_content)
    assert output.records == [
        FetchRecord(
            entity="customers",
            record_id="customer-1",
            attributes={
                "customer_id": "customer-1",
                "region_id": "region-12-35",
                "dollar_weight": 40.5,
            },
        )
    ]
    assert output.next_cursor is None
    assert invalid.is_error is True
    assert isinstance(invalid.structured_content, dict)
    assert invalid.structured_content["code"] == "INVALID_FIELD"
    assert invalid.structured_content["details"] == {
        "entity": "predictions",
        "field": "region_id",
    }


@pytest.mark.asyncio
async def test_ogx_stringified_json_arguments_are_normalized() -> None:
    records = [_customer(f"customer-{index:02d}", 40.5 + index) for index in range(11)]
    server = create_server(InMemoryDataFetchClient(records), max_fetch_rows=100)

    async with Client(server) as client:
        result = await client.call_tool(
            "fetch_customer_data",
            {
                "entity": "customers",
                "ids": "null",
                "field_aliases": json.dumps(["customer_id", "region_id", "dollar_weight"]),
                "filters": json.dumps(
                    [{"field": "region_id", "operator": "eq", "value": "region-12-35"}]
                ),
                "sort": "null",
                "limit": "100",
                "cursor": "null",
            },
            raise_on_error=False,
        )

    assert result.is_error is not True
    output = FetchCustomerDataOutput.model_validate(result.structured_content)
    assert len(output.records) == 10
    assert output.records[0].record_id == "customer-00"
    assert output.records[-1].record_id == "customer-09"
    assert output.next_cursor is not None


@pytest.mark.asyncio
async def test_region_churn_summary_is_deterministic() -> None:
    records = [
        _customer("customer-1", 40.5, "region-12-35"),
        _customer("customer-2", 92.25, "region-12-35"),
        _customer("customer-3", 12.75, "region-99-99"),
        _prediction("customer-1", 0, 40.5),
        _prediction("customer-2", 1, 92.25),
        _prediction("customer-3", 1, 12.75),
    ]
    server = create_server(InMemoryDataFetchClient(records), max_fetch_rows=100)

    async with Client(server) as client:
        result = await client.call_tool(
            "summarize_region_churn",
            {
                "region_id": "region-12-35",
                "scoring_run_id": "e1462aa5-5f14-4e6d-80cc-aa145b5d44bf",
            },
        )

    assert result.is_error is not True
    output = RegionChurnSummaryOutput.model_validate(result.structured_content)
    assert output.region_id == "region-12-35"
    assert output.scoring_run_id == UUID("e1462aa5-5f14-4e6d-80cc-aa145b5d44bf")
    assert output.model_type == "churn"
    assert output.customer_count == 2
    assert [
        (item.class_id, item.customer_count, item.dollar_weight_sum) for item in output.class_counts
    ] == [
        (0, 1, 40.5),
        (1, 1, 92.25),
    ]
    assert output.total_dollar_weight == 132.75
    assert [item.customer_id for item in output.top_customers] == ["customer-2", "customer-1"]


@pytest.mark.asyncio
async def test_region_queries_have_bounded_default_and_optional_limit() -> None:
    records = [_customer(f"customer-{index:02d}", 40.5 + index) for index in range(11)]
    server = create_server(InMemoryDataFetchClient(records), max_fetch_rows=100)

    async with Client(server) as client:
        result = await client.call_tool(
            "fetch_customer_data",
            {
                "entity": "customers",
                "field_aliases": ["customer_id", "region_id"],
                "filters": [{"field": "region_id", "operator": "eq", "value": "region-12-35"}],
            },
            raise_on_error=False,
        )

    assert result.is_error is not True
    output = FetchCustomerDataOutput.model_validate(result.structured_content)
    assert len(output.records) == 10
    assert output.next_cursor is not None


@pytest.mark.asyncio
async def test_omitted_empty_and_explicit_fields_share_the_default_shape() -> None:
    client = InMemoryDataFetchClient([_customer("customer-1", 40.5)])
    base: dict[str, object] = {"entity": "customers", "ids": ["customer-1"], "limit": 5}
    explicit = ["customer_id", "plan_type", "dollar_weight", "region_id"]

    omitted = await client.fetch_customer_data(FetchCustomerDataInput.model_validate(base))
    empty = await client.fetch_customer_data(
        FetchCustomerDataInput.model_validate({**base, "field_aliases": []})
    )
    listed = await client.fetch_customer_data(
        FetchCustomerDataInput.model_validate({**base, "field_aliases": explicit})
    )

    assert omitted.to_wire() == empty.to_wire() == listed.to_wire()
    assert list(omitted.records[0].attributes) == explicit


@pytest.mark.asyncio
async def test_unknown_alias_returns_a_structured_error_without_sql_details() -> None:
    server = create_server(
        InMemoryDataFetchClient([_customer("customer-1", 40.5)]),
        max_fetch_rows=10,
    )

    async with Client(server) as client:
        result = await client.call_tool(
            "fetch_customer_data",
            {
                "entity": "customers",
                "ids": ["customer-1"],
                "field_aliases": ["private_column"],
                "limit": 1,
            },
            raise_on_error=False,
        )

    assert result.is_error is True
    assert isinstance(result.structured_content, dict)
    error = cast(dict[str, object], result.structured_content)
    assert error["code"] == "INVALID_FIELD"
    assert isinstance(error["request_id"], str)
    assert "sql" not in str(error).casefold()
