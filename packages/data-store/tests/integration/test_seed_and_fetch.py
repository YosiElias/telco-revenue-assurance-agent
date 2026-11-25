from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from telco_prediction.cache import PredictionCache
from telco_prediction.churn import ChurnPrediction, ChurnPredictor
from telco_prediction.fraud import FraudPrediction, FraudPredictor
from telco_prediction.qoe import QoePrediction, QoePredictor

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


class RecordingChurnClient:
    def __init__(self) -> None:
        self.inputs: list[list[list[float]]] = []

    async def infer(self, inputs, *, datatype: str = "FP32"):
        assert datatype == "FP32"
        self.inputs.append([list(row) for row in inputs])
        return [[0.9] for _ in inputs]


class RecordingFraudClient:
    def __init__(self) -> None:
        self.inputs: list[list[list[float]]] = []

    async def infer(self, inputs, *, datatype: str = "FP32"):
        assert datatype == "FP32"
        self.inputs.append([list(row) for row in inputs])
        return [[0.1], [0.9]][: len(inputs)]


class RecordingQoeClient:
    def __init__(self) -> None:
        self.inputs: list[list[list[float]]] = []

    async def infer(self, inputs, *, datatype: str = "FP32"):
        assert datatype == "FP32"
        self.inputs.append([list(row) for row in inputs])
        return [[2.5], [8.5]][: len(inputs)]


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

        churn_client = RecordingChurnClient()
        churn_predictor = ChurnPredictor(
            fetcher, churn_client, cache=PredictionCache[ChurnPrediction]()
        )
        churn_predictions = await churn_predictor.predict_churn(["C1", "UNKNOWN"])
        assert [
            (prediction.customer_id, prediction.churn_label)
            for prediction in churn_predictions
        ] == [("C1", "Will Churn")]
        assert churn_client.inputs == [[[80.0, 0.0]]]

        fraud_client = RecordingFraudClient()
        fraud_predictor = FraudPredictor(
            fetcher, fraud_client, cache=PredictionCache[FraudPrediction]()
        )
        fraud_predictions = await fraud_predictor.predict_fraud(["C1", "UNKNOWN"])
        assert [
            (prediction.transaction_id, prediction.customer_id, prediction.fraud_label)
            for prediction in fraud_predictions
        ] == [
            ("rafm-000000001", "C1", "Non-Fraud"),
            ("rafm-000000002", "C1", "Fraud"),
        ]
        assert fraud_client.inputs == [
            [
                [0.0, 10.0, 1.5, 2.0, 1.0, 0.0, 2.5, 3.0, 0.0, 12.0, 1.7, 2.7],
                [0.0, 20.0, 2.5, 3.0, 0.0, 1.0, 3.5, 4.0, 1.0, 22.0, 2.7, 3.7],
            ]
        ]

        qoe_client = RecordingQoeClient()
        qoe_predictor = QoePredictor(fetcher, qoe_client, cache=PredictionCache[QoePrediction]())
        qoe_predictions = await qoe_predictor.predict_qoe(["C1", "UNKNOWN", "C2"])
        assert [
            (
                prediction.customer_id,
                prediction.latitude,
                prediction.longitude,
                prediction.qoe_score,
            )
            for prediction in qoe_predictions
        ] == [
            ("C1", 1.1, 1.2, 2.5),
            ("C2", 11.8, 11.1, 8.5),
        ]
        assert qoe_client.inputs == [[[1.1, 1.2, 1.0, 0.0], [11.8, 11.1, 2.0, 0.0]]]
    finally:
        await engine.dispose()
