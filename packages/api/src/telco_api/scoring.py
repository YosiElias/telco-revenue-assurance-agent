from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from telco_api.schemas import (
    MetricsResponse,
    OverallMetric,
    RegionMetric,
    ScoringRunResponse,
    ScoringStatus,
)
from telco_data_store.models import (
    ChurnResult,
    Customer,
    FraudResult,
    QoeResult,
    ScoringRun,
    TelcoTransaction,
)
from telco_prediction.churn import ChurnPredictor
from telco_prediction.fraud import FraudPredictor
from telco_prediction.qoe import QoePredictor


class ScoringConflictError(RuntimeError):
    pass


class ScoringService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        churn_predictor: ChurnPredictor,
        fraud_predictor: FraudPredictor,
        qoe_predictor: QoePredictor,
    ):
        self.session_factory = session_factory
        self.churn_predictor = churn_predictor
        self.fraud_predictor = fraud_predictor
        self.qoe_predictor = qoe_predictor

    async def start(self) -> ScoringRunResponse:
        async with self.session_factory() as session:
            running = await session.scalar(
                select(ScoringRun)
                .where(ScoringRun.status == ScoringStatus.RUNNING)
                .order_by(ScoringRun.started_at.desc())
                .limit(1)
            )
            if running is not None:
                raise ScoringConflictError("a scoring run is already in progress")

            run = ScoringRun(status=ScoringStatus.RUNNING, started_at=datetime.now(UTC))
            session.add(run)
            await session.commit()
            return self._run_response(run)

    async def execute(self, run_id: UUID) -> None:
        try:
            await self._execute_successful_run(run_id)
        except Exception as error:
            await self._fail_run(run_id, str(error))

    async def _execute_successful_run(self, run_id: UUID) -> None:
        async with self.session_factory() as session:
            run = await session.get(ScoringRun, run_id)
            if run is None or run.status != ScoringStatus.RUNNING:
                return

            customer_ids = list(
                await session.scalars(select(Customer.customer_id).order_by(Customer.customer_id))
            )
            transaction_ids = set(
                await session.scalars(select(TelcoTransaction.transaction_id))
            )
            churn_predictions, fraud_predictions, qoe_predictions = await asyncio.gather(
                self.churn_predictor.predict_churn(customer_ids),
                self.fraud_predictor.predict_fraud(customer_ids),
                self.qoe_predictor.predict_qoe(customer_ids),
            )

            self._validate_prediction_coverage(
                customer_ids=customer_ids,
                transaction_ids=transaction_ids,
                churn_predictions=churn_predictions,
                fraud_predictions=fraud_predictions,
                qoe_predictions=qoe_predictions,
            )

            run.customer_count = len(customer_ids)
            run.transaction_count = len(transaction_ids)
            run.churn_prediction_count = len(churn_predictions)
            run.fraud_prediction_count = len(fraud_predictions)
            run.qoe_prediction_count = len(qoe_predictions)
            run.fraud_count = sum(
                prediction.fraud_label == "Fraud" for prediction in fraud_predictions
            )
            run.status = ScoringStatus.COMPLETED
            run.completed_at = datetime.now(UTC)
            run.error_message = None

            session.add_all(
                ChurnResult(
                    run_id=run.id,
                    customer_id=prediction.customer_id,
                    churn_label=prediction.churn_label,
                    probability=prediction.probability,
                )
                for prediction in churn_predictions
            )
            session.add_all(
                FraudResult(
                    run_id=run.id,
                    transaction_id=prediction.transaction_id,
                    customer_id=prediction.customer_id,
                    fraud_label=prediction.fraud_label,
                    probability=prediction.probability,
                )
                for prediction in fraud_predictions
            )
            session.add_all(
                QoeResult(
                    run_id=run.id,
                    customer_id=prediction.customer_id,
                    latitude=prediction.latitude,
                    longitude=prediction.longitude,
                    qoe_score=prediction.qoe_score,
                )
                for prediction in qoe_predictions
            )
            await session.commit()

    async def _fail_run(self, run_id: UUID, message: str) -> None:
        async with self.session_factory() as session:
            run = await session.get(ScoringRun, run_id)
            if run is None or run.status != ScoringStatus.RUNNING:
                return
            run.status = ScoringStatus.FAILED
            run.completed_at = datetime.now(UTC)
            run.error_message = message[:2000]
            await session.commit()

    async def latest_run(self) -> ScoringRunResponse | None:
        async with self.session_factory() as session:
            run = await session.scalar(
                select(ScoringRun).order_by(ScoringRun.started_at.desc()).limit(1)
            )
            return self._run_response(run) if run is not None else None

    async def metrics(self) -> MetricsResponse:
        async with self.session_factory() as session:
            latest = await session.scalar(
                select(ScoringRun).order_by(ScoringRun.started_at.desc()).limit(1)
            )
            completed = await session.scalar(
                select(ScoringRun)
                .where(ScoringRun.status == ScoringStatus.COMPLETED)
                .order_by(ScoringRun.started_at.desc())
                .limit(1)
            )
            if completed is None:
                return MetricsResponse(
                    run=self._run_response(latest) if latest is not None else None,
                    overall=OverallMetric(churn_rate=None, fraud_count=0, average_qoe=None),
                    worst_region=None,
                )

            churn_total = await session.scalar(
                select(func.count())
                .select_from(ChurnResult)
                .where(ChurnResult.run_id == completed.id)
            )
            churn_positive = await session.scalar(
                select(func.count())
                .select_from(ChurnResult)
                .where(ChurnResult.run_id == completed.id, ChurnResult.churn_label == "Will Churn")
            )
            fraud_count = await session.scalar(
                select(func.count())
                .select_from(FraudResult)
                .where(FraudResult.run_id == completed.id, FraudResult.fraud_label == "Fraud")
            )
            qoe_average = await session.scalar(
                select(func.avg(QoeResult.qoe_score)).where(QoeResult.run_id == completed.id)
            )
            region_rows = (
                await session.execute(
                    select(Customer.region, func.avg(QoeResult.qoe_score), func.count())
                    .join(QoeResult, QoeResult.customer_id == Customer.customer_id)
                    .where(QoeResult.run_id == completed.id)
                    .group_by(Customer.region)
                    .order_by(Customer.region)
                )
            ).all()

            regions = [
                RegionMetric(region=region, average_qoe=float(average), customer_count=int(count))
                for region, average, count in region_rows
            ]
            worst_region = min(regions, key=lambda metric: (metric.average_qoe, metric.region))
            empty = churn_total == 0 and fraud_count == 0 and not regions
            return MetricsResponse(
                run=self._run_response(latest) if latest is not None else None,
                overall=OverallMetric(
                    churn_rate=(int(churn_positive) / int(churn_total)) if churn_total else None,
                    fraud_count=int(fraud_count),
                    average_qoe=float(qoe_average) if qoe_average is not None else None,
                ),
                regions=regions,
                worst_region=worst_region if regions else None,
                empty=empty,
            )

    @staticmethod
    def _validate_prediction_coverage(
        *,
        customer_ids: list[str],
        transaction_ids: set[str],
        churn_predictions: Any,
        fraud_predictions: Any,
        qoe_predictions: Any,
    ) -> None:
        expected_customers = set(customer_ids)
        if {prediction.customer_id for prediction in churn_predictions} != expected_customers:
            raise RuntimeError("churn model did not return one prediction for every customer")
        if {prediction.transaction_id for prediction in fraud_predictions} != transaction_ids:
            raise RuntimeError("fraud model did not return one prediction for every transaction")
        if {prediction.customer_id for prediction in qoe_predictions} != expected_customers:
            raise RuntimeError("QoE model did not return one prediction for every customer")

    @staticmethod
    def _run_response(run: ScoringRun) -> ScoringRunResponse:
        return ScoringRunResponse(
            id=run.id,
            status=ScoringStatus(run.status),
            started_at=run.started_at,
            completed_at=run.completed_at,
            customer_count=run.customer_count,
            transaction_count=run.transaction_count,
            churn_prediction_count=run.churn_prediction_count,
            fraud_prediction_count=run.fraud_prediction_count,
            qoe_prediction_count=run.qoe_prediction_count,
            fraud_count=run.fraud_count,
            error_message=run.error_message,
        )
