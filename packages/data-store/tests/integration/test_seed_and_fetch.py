from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from telco_data_store.fetch import create_customer_data_fetcher
from telco_data_store.models import Base
from telco_data_store.seed import SeedRunner
from telco_data_store.settings import fixture_seed_settings

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL must point to a disposable PostgreSQL-compatible database",
)


async def test_postgres_seed_and_fetch() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DROP VIEW IF EXISTS latest_customer_cycles"))
            await connection.run_sync(Base.metadata.drop_all)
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
                text(
                    "CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"
                )
            )
            await connection.execute(text("DELETE FROM alembic_version"))
            await connection.execute(text("INSERT INTO alembic_version VALUES ('0001')"))

        settings = fixture_seed_settings(
            DATABASE_URL,
            FIXTURES / "churn.csv",
            FIXTURES / "qoe.csv",
            FIXTURES / "rafm.csv",
            schema_wait_timeout_seconds=2,
            batch_size=2,
        )
        runner = SeedRunner(settings, engine=engine)
        first = await runner.run()
        second = await runner.run()
        assert first == second
        assert first.transaction_count == 4
        assert await runner.count("transactions") == 4

        fetcher = create_customer_data_fetcher(async_sessionmaker(engine, expire_on_commit=False))
        result = await fetcher.fetch_customer_data(
            ["C1", "UNKNOWN"], ["customer_id", "plan_type", "fraud"]
        )
        assert [customer["customer_id"] for customer in result.customers] == ["C1"]
        assert all(transaction["plan_type"] == "prepaid" for transaction in result.transactions)
    finally:
        await engine.dispose()
