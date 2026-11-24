from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from telco_data_store.fetch import FieldValidationError, create_customer_data_fetcher
from telco_data_store.models import Base, Customer, TelcoTransaction


@pytest.fixture
async def session_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'fetch.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Customer(
                customer_id="C1",
                dollar_weight=Decimal("50"),
                latitude=1.2,
                longitude=1.4,
                region="0:0",
                season="winter",
                weather="clear",
                plan_type="prepaid",
                latest_billing_cycle_start=datetime(2024, 2, 1, tzinfo=UTC),
                latest_total_bill_amount=Decimal("80"),
                latest_has_churned=True,
                source_payload={"CustomerID": "C1"},
            )
        )
        session.add(
            TelcoTransaction(
                transaction_id="rafm-000000001",
                source_row_number=1,
                customer_id="C1",
                call_duration=10.0,
                data_usage=1.5,
                sms_count=2,
                roaming_indicator=True,
                mobile_wallet_use=False,
                plan_type="prepaid",
                cost=2.5,
                cellular_location_distance=3.0,
                personal_pin_used=False,
                avg_call_duration=12.0,
                avg_data_usage=1.7,
                avg_cost=2.7,
                fraud=False,
                source_payload={"Plan_Type": "prepaid"},
            )
        )
        await session.commit()
    yield factory
    await engine.dispose()


async def test_fetch_projects_requested_ids_and_union_fields(session_factory) -> None:
    fetcher = create_customer_data_fetcher(session_factory)
    result = await fetcher.fetch_customer_data(
        ["UNKNOWN", "C1", "C1"], ["customer_id", "cost", "fraud"]
    )
    assert result.customers == [{"customer_id": "C1"}]
    assert result.transactions == [{"customer_id": "C1", "cost": 2.5, "fraud": False}]


async def test_fetch_returns_json_safe_all_fields(session_factory) -> None:
    fetcher = create_customer_data_fetcher(session_factory)
    result = await fetcher.fetch_customer_data(["C1"])
    customer = result.customers[0]
    transaction = result.transactions[0]
    assert customer["dollar_weight"] == 50.0
    assert customer["latest_billing_cycle_start"].startswith("2024-02-01T00:00:00")
    assert transaction["transaction_id"] == "rafm-000000001"
    assert result.model_dump_json()


async def test_empty_input_returns_empty_result(session_factory) -> None:
    fetcher = create_customer_data_fetcher(session_factory)
    result = await fetcher.fetch_customer_data([])
    assert result.customers == []
    assert result.transactions == []


async def test_invalid_field_fails_before_query() -> None:
    class FailingFactory:
        def __call__(self):
            raise AssertionError("session must not be created")

    fetcher = create_customer_data_fetcher(FailingFactory())
    with pytest.raises(FieldValidationError, match="invalid field"):
        await fetcher.fetch_customer_data(["C1"], ["customer_id", "source_payload"])
