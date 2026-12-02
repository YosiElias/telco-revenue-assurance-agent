from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from telco_data_store.cli import _seed_settings
from telco_data_store.fetch import create_customer_data_fetcher
from telco_data_store.models import Base
from telco_data_store.seed import SeedRunner
from telco_data_store.settings import fixture_seed_settings

FIXTURES = Path(__file__).parent / "fixtures"


def test_fixture_seed_settings_use_cli_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELCO_DATABASE_URL", "postgresql+asyncpg://from-env:5432/telco")
    args = Namespace(
        profile="fixture",
        database_url="postgresql+asyncpg://from-cli:5432/telco",
        churn_path="churn.csv",
        qoe_path="qoe.csv",
        rafm_path="rafm.csv",
        random_seed=42,
        qoe_churn_coupling=0.75,
        schema_wait_timeout_seconds=3,
        batch_size=2,
    )

    assert _seed_settings(args).database_url == args.database_url


@pytest.fixture
async def database_url(tmp_path: Path) -> str:
    return f"sqlite+aiosqlite:///{tmp_path / 'telco.db'}"


@pytest.fixture
async def migrated_engine(database_url: str):
    engine = create_async_engine(database_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.execute(
            text(
                """
                CREATE VIEW latest_customer_cycles AS
                SELECT customer_id, billing_cycle_start, total_bill_amount, has_churned,
                       source_row_number
                FROM (
                    SELECT billing_cycles.*, ROW_NUMBER() OVER (
                        PARTITION BY customer_id
                        ORDER BY billing_cycle_start DESC, source_row_number DESC
                    ) AS cycle_rank
                    FROM billing_cycles
                ) ranked_cycles
                WHERE cycle_rank = 1
                """
            )
        )
        await connection.execute(
            text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        )
        await connection.execute(text("INSERT INTO alembic_version VALUES ('0002')"))
    yield engine
    await engine.dispose()


async def test_seed_is_atomic_idempotent_and_queryable(migrated_engine, database_url) -> None:
    settings = fixture_seed_settings(
        database_url,
        FIXTURES / "churn.csv",
        FIXTURES / "qoe.csv",
        FIXTURES / "rafm.csv",
        schema_wait_timeout_seconds=1,
        batch_size=2,
    )
    runner = SeedRunner(settings, engine=migrated_engine)
    first = await runner.run()
    second = await runner.run()
    assert first == second
    assert (first.customer_count, first.billing_cycle_count) == (2, 4)
    assert (first.qoe_location_count, first.transaction_count) == (8, 4)
    assert await runner.count("customers") == 2
    assert await runner.count("billing_cycles") == 4
    assert await runner.count("qoe_locations") == 8
    assert await runner.count("transactions") == 4
    assert await runner.count("seed_runs") == 1

    async with migrated_engine.connect() as connection:
        latest = (
            await connection.execute(
                text(
                    "SELECT customer_id, total_bill_amount FROM latest_customer_cycles "
                    "ORDER BY customer_id"
                )
            )
        ).all()
        payload = (
            await connection.execute(
                text("SELECT source_payload FROM billing_cycles WHERE source_row_number = 1")
            )
        ).scalar_one()
    assert latest == [("C1", 80), ("C2", 70)]
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert payload["CustomerID"] == "C1"
    assert payload["TotalBillAmount"] == "20"

    session_factory = async_sessionmaker(migrated_engine, expire_on_commit=False)
    fetcher = create_customer_data_fetcher(session_factory)
    result = await fetcher.fetch_customer_data(["C1", "UNKNOWN"], ["customer_id", "plan_type"])
    assert [customer["customer_id"] for customer in result.customers] == ["C1"]
    assert all(transaction["plan_type"] == "prepaid" for transaction in result.transactions)
