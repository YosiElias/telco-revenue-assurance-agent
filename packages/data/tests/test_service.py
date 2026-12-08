"""Behaviour tests for the SQLAlchemy provider and the shipped fake.

One behaviour per test, observable behaviour only. Every acceptance
criterion of the data-fetch-tool work unit that names test_service.py is
covered here: chunked order-preserving fetches with a query counter (ac-3),
SQL-side metric aggregates (ac-4), restart-surviving scoring persistence
(ac-5), closed-session DTO access with no lazy loads (ac-6), the bounded
black-holed health probe (ac-8), and the latest-cycle-per-customer churn
projection (ac-9). The conformance battery pins the fake to the provider.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Callable, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import NoReturn, cast

import pytest
import sqlalchemy as sa
from conftest import BlackHoleEngine, QueryCounter, make_single_cycle_customer
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from common.errors import (
    InternalError,
    NotFoundError,
    UpstreamDependency,
    UpstreamUnavailableError,
)
from data import (
    ChatMessageRecord,
    ChatMessageWrite,
    ChatSessionRecord,
    ChurnFeaturesRecord,
    CustomerFilters,
    CustomerLocationRecord,
    CustomerRecord,
    DatabaseManager,
    DataService,
    InMemoryDataService,
    PredictionWrite,
    ScoringRunRecord,
    SqlAlchemyDataService,
    TransactionRecord,
    get_db,
    set_database_manager,
)
from data.models import ChatSession, Prediction, ScoringRun

# Predictions shared by the metrics test and the conformance battery: qoe
# scores are binary-exact so SQL AVG and the fake's in-memory average agree
# bit for bit regardless of scan order.
BATTERY_PREDICTIONS: tuple[PredictionWrite, ...] = (
    PredictionWrite(model="churn", customer_id="C-100", label="Will Churn", score=0.9),
    PredictionWrite(model="churn", customer_id="C-200", label="Will Not Churn", score=0.2),
    PredictionWrite(model="churn", customer_id="C-300", label="Will Churn", score=0.75),
    PredictionWrite(model="churn", customer_id="C-400", label="Will Not Churn", score=0.1),
    PredictionWrite(model="qoe", customer_id="C-100", label="QoE", score=0.75),
    PredictionWrite(model="qoe", customer_id="C-200", label="QoE", score=0.5),
    PredictionWrite(model="qoe", customer_id="C-300", label="QoE", score=0.25),
    PredictionWrite(model="qoe", customer_id="C-400", label="QoE", score=0.5),
    PredictionWrite(
        model="fraud", customer_id="C-100", transaction_id=1, label="Non-Fraud", score=0.2
    ),
    PredictionWrite(model="fraud", customer_id="C-100", transaction_id=2, label="Fraud", score=0.9),
    PredictionWrite(
        model="fraud", customer_id="C-300", transaction_id=4, label="Fraud", score=0.85
    ),
)


class TestFetchCustomers:
    async def test_returns_every_row_once_in_input_order(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.fetch_customers(["C-300", "C-100", "C-999"])
        assert [(r.CustomerID, r.BillingCycleStart) for r in records] == [
            ("C-300", date(2026, 1, 5)),
            ("C-100", date(2026, 1, 5)),
            ("C-100", date(2026, 2, 5)),
        ]

    async def test_input_duplicates_fetch_each_row_once(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.fetch_customers(["C-100", "C-100"])
        assert len(records) == 2
        assert {r.BillingCycleStart for r in records} == {
            date(2026, 1, 5),
            date(2026, 2, 5),
        }

    async def test_full_records_populate_every_field(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.fetch_customers(["C-100"])
        record = records[0]
        assert record.CustomerID == "C-100"
        assert record.region == "region-01"
        assert record.plan_type == "Postpaid"
        assert record.dollar_weight == 100.0
        assert record.TotalBillAmount == 100.0
        assert record.BillingCycleEnd == date(2026, 2, 1)
        assert record.Churn == 0

    async def test_fields_projection_returns_requested_fields_only(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.fetch_customers(
            ["C-100"], fields=["CustomerID", "region", "dollar_weight"]
        )
        assert len(records) == 2
        for record in records:
            assert record.CustomerID == "C-100"
            assert record.region == "region-01"
            assert record.dollar_weight == 100.0
            assert record.TotalBillAmount is None
            assert record.Churn is None

    async def test_projection_without_the_grouping_key_still_groups(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        # CustomerID is not requested; it keys the order-preserving assembly
        # anyway and comes back None under the projection.
        records = await service.fetch_customers(["C-200"], fields=["region"])
        assert len(records) == 2
        assert all(record.region == "region-01" for record in records)
        assert all(record.CustomerID is None for record in records)

    async def test_chunked_fetch_uses_exactly_ceiling_selects(
        self,
        session: AsyncSession,
        engine: AsyncEngine,
        query_counter: QueryCounter,
    ) -> None:
        # Ten single-cycle customers; batch size 3 -> exactly ceil(10/3) = 4
        # SELECTs, every row exactly once, input order preserved (ac-3).
        ids = [f"C-{1000 + index}" for index in range(10)]
        session.add_all(
            make_single_cycle_customer(customer_id, date(2026, 1, 1)) for customer_id in ids
        )
        await session.flush()
        service = SqlAlchemyDataService(session, engine=engine, chunk_size=3)
        records = await service.fetch_customers(ids)
        assert [r.CustomerID for r in records] == ids
        assert query_counter.selects == 4


class TestSearchCustomers:
    async def test_region_filter_orders_by_customer_then_cycle(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.search_customers(CustomerFilters(region="region-01"))
        assert [(r.CustomerID, r.BillingCycleStart) for r in records] == [
            ("C-100", date(2026, 1, 5)),
            ("C-100", date(2026, 2, 5)),
            ("C-200", date(2026, 1, 5)),
            ("C-200", date(2026, 2, 5)),
        ]

    async def test_plan_type_filter(self, service: SqlAlchemyDataService, seeded: None) -> None:
        records = await service.search_customers(CustomerFilters(plan_type="Prepaid"))
        assert [r.CustomerID for r in records] == ["C-300", "C-500", "C-500"]

    async def test_combined_filters_intersect(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.search_customers(
            CustomerFilters(region="region-02", plan_type="Postpaid")
        )
        assert [r.CustomerID for r in records] == ["C-400"]

    async def test_customer_ids_filter_orders_by_customer_id(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.search_customers(CustomerFilters(customer_ids=["C-300", "C-100"]))
        assert [r.CustomerID for r in records] == ["C-100", "C-100", "C-300"]

    async def test_churn_label_matches_the_latest_cycle_only(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        # Latest-cycle semantics: C-100's latest cycle is churn=1, C-200's
        # latest is churn=0 even though an older cycle carries churn=1.
        positives = await service.search_customers(CustomerFilters(churn_label=1))
        assert [r.CustomerID for r in positives] == ["C-100", "C-100", "C-400"]
        negatives = await service.search_customers(CustomerFilters(churn_label=0))
        assert [r.CustomerID for r in negatives] == [
            "C-200",
            "C-200",
            "C-300",
            "C-500",
            "C-500",
        ]

    async def test_limit_caps_rows_after_ordering(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.search_customers(CustomerFilters(region="region-01"), limit=3)
        assert [r.CustomerID for r in records] == ["C-100", "C-100", "C-200"]

    async def test_limit_zero_returns_nothing(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.search_customers(CustomerFilters(), limit=0)
        assert records == []

    async def test_no_filters_returns_every_row_ordered(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.search_customers(CustomerFilters())
        assert [r.CustomerID for r in records] == [
            "C-100",
            "C-100",
            "C-200",
            "C-200",
            "C-300",
            "C-400",
            "C-500",
            "C-500",
        ]

    async def test_fields_projection(self, service: SqlAlchemyDataService, seeded: None) -> None:
        records = await service.search_customers(
            CustomerFilters(region="region-03"), fields=["CustomerID", "weather"]
        )
        assert [r.weather for r in records] == ["Snow", "Snow"]
        assert all(r.region is None for r in records)


class TestFetchTransactions:
    async def test_fetch_by_ids_in_input_order(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.fetch_transactions([4, 1, 99])
        assert [(r.id, r.customer_id) for r in records] == [
            (4, "C-300"),
            (1, "C-100"),
        ]

    async def test_fetch_by_customer_orders_by_customer_then_id(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        records = await service.fetch_transactions_by_customer(["C-300", "C-100"])
        assert [(r.id, r.customer_id) for r in records] == [
            (4, "C-300"),
            (1, "C-100"),
            (2, "C-100"),
        ]

    async def test_fields_projection(self, service: SqlAlchemyDataService, seeded: None) -> None:
        records = await service.fetch_transactions([1], fields=["id", "Fraud"])
        record = records[0]
        assert (record.id, record.Fraud) == (1, 0)
        assert record.customer_id is None
        assert record.Cost is None

    async def test_chunked_fetch_uses_exactly_ceiling_selects(
        self,
        service: SqlAlchemyDataService,
        seeded: None,
        query_counter: QueryCounter,
    ) -> None:
        # Four seeded transactions, batch size 3 -> exactly ceil(4/3) = 2.
        records = await service.fetch_transactions([1, 2, 3, 4])
        assert [r.id for r in records] == [1, 2, 3, 4]
        assert query_counter.selects == 2


class TestChurnFeatures:
    async def test_returns_the_latest_cycle_per_customer(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        features = await service.fetch_churn_features(["C-100", "C-200"])
        assert [(f.CustomerID, f.BillingCycleStart, f.PaymentStatus) for f in features] == [
            ("C-100", date(2026, 2, 5), "Unpaid"),
            ("C-200", date(2026, 2, 5), "Unpaid"),
        ]

    async def test_ties_break_on_the_lowest_surrogate_id(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        # C-500 has two rows on the same latest BillingCycleStart; the first
        # inserted (lowest id) wins.
        features = await service.fetch_churn_features(["C-500"])
        assert len(features) == 1
        assert features[0].PaymentStatus == "Paid"
        assert features[0].TotalBillAmount == 10.0

    async def test_missing_customers_are_simply_absent(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        assert await service.fetch_churn_features(["C-999"]) == []

    async def test_input_order_is_preserved(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        features = await service.fetch_churn_features(["C-400", "C-100"])
        assert [f.CustomerID for f in features] == ["C-400", "C-100"]


class TestCustomerLocations:
    async def test_returns_locations_in_input_order(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        locations = await service.fetch_customer_locations(["C-400", "C-999", "C-100"])
        assert [(loc.CustomerID, loc.region, loc.latitude, loc.season) for loc in locations] == [
            ("C-400", "region-02", 7.0, "Spring"),
            ("C-100", "region-01", 1.0, "Winter"),
        ]


class TestMetricsSummary:
    async def test_no_scoring_run_yields_all_none(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        metrics = await service.get_metrics_summary()
        assert metrics.run_id is None
        assert metrics.customers_scored is None
        assert metrics.transactions_scored is None
        assert metrics.overall_churn_rate is None
        assert metrics.fraud_count is None
        assert metrics.avg_qoe_by_region is None
        assert metrics.worst_region is None
        assert metrics.revenue_at_risk is None
        assert metrics.total_revenue_scored is None
        assert metrics.generated_at is not None

    async def test_only_pending_runs_do_not_count(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        run = await service.create_scoring_run()
        await service.record_predictions(run.run_id, BATTERY_PREDICTIONS)
        metrics = await service.get_metrics_summary()
        assert metrics.run_id is None

    async def test_completed_run_metrics_are_sql_side_group_results(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        run = await service.create_scoring_run()
        await service.update_scoring_run(run.run_id, status="completed", finished=True)
        await service.record_predictions(run.run_id, BATTERY_PREDICTIONS)
        metrics = await service.get_metrics_summary()
        assert metrics.run_id == run.run_id
        assert metrics.customers_scored == 4
        assert metrics.transactions_scored == 3
        assert metrics.overall_churn_rate == pytest.approx(0.5)
        assert metrics.fraud_count == 2
        assert metrics.avg_qoe_by_region is not None
        regions = metrics.avg_qoe_by_region
        assert [(entry.region, entry.customers_scored) for entry in regions] == [
            ("region-01", 2),
            ("region-02", 2),
        ]
        assert regions[0].avg_qoe == pytest.approx(0.625)
        assert regions[1].avg_qoe == pytest.approx(0.375)
        assert metrics.worst_region == "region-02"
        assert metrics.revenue_at_risk == pytest.approx(160.0)
        assert metrics.total_revenue_scored == pytest.approx(280.0)

    async def test_latest_completed_run_wins(
        self,
        service: SqlAlchemyDataService,
        seeded: None,
        session: AsyncSession,
    ) -> None:
        older = await service.create_scoring_run()
        newer = await service.create_scoring_run()
        # sqlite CURRENT_TIMESTAMP is second-granular: force distinct order.
        await session.execute(
            sa.update(ScoringRun)
            .where(ScoringRun.id == older.run_id)
            .values(created_at=datetime(2026, 1, 1, 10, 0, 0))
        )
        await session.execute(
            sa.update(ScoringRun)
            .where(ScoringRun.id == newer.run_id)
            .values(created_at=datetime(2026, 1, 1, 11, 0, 0))
        )
        await session.flush()
        await service.update_scoring_run(older.run_id, status="completed", finished=True)
        await service.update_scoring_run(newer.run_id, status="completed", finished=True)
        await service.record_predictions(
            older.run_id,
            [PredictionWrite(model="churn", customer_id="C-100", label="Will Churn", score=0.9)],
        )
        await service.record_predictions(
            newer.run_id,
            [
                PredictionWrite(
                    model="churn",
                    customer_id="C-100",
                    label="Will Not Churn",
                    score=0.1,
                )
            ],
        )
        metrics = await service.get_metrics_summary()
        assert metrics.run_id == newer.run_id
        assert metrics.overall_churn_rate == pytest.approx(0.0)
        assert metrics.customers_scored == 1

    async def test_completed_run_without_predictions_reports_zero_counts(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        run = await service.create_scoring_run()
        await service.update_scoring_run(run.run_id, status="completed", finished=True)
        metrics = await service.get_metrics_summary()
        assert metrics.run_id == run.run_id
        assert metrics.customers_scored == 0
        assert metrics.transactions_scored == 0
        assert metrics.overall_churn_rate is None
        assert metrics.fraud_count == 0
        assert metrics.avg_qoe_by_region == []
        assert metrics.worst_region is None
        assert metrics.revenue_at_risk is None
        assert metrics.total_revenue_scored is None


class TestScoringRuns:
    async def test_created_run_starts_pending_with_zero_progress(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        run = await service.create_scoring_run()
        assert run.status == "pending"
        assert (
            run.total_customers,
            run.processed_customers,
            run.failed_customers,
        ) == (0, 0, 0)
        assert run.created_at is not None
        assert run.started_at is None
        assert run.finished_at is None
        assert run.error is None

    async def test_partial_update_touches_only_given_fields(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        run = await service.create_scoring_run()
        updated = await service.update_scoring_run(
            run.run_id, status="processing", total_customers=7
        )
        assert updated.status == "processing"
        assert updated.total_customers == 7
        assert updated.processed_customers == 0
        finished = await service.update_scoring_run(
            run.run_id, status="completed", processed_customers=7, finished=True
        )
        assert finished.status == "completed"
        assert finished.finished_at is not None
        assert finished.error is None

    async def test_get_missing_run_returns_none(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        assert await service.get_scoring_run(uuid.uuid4()) is None

    async def test_update_missing_run_raises_not_found(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        with pytest.raises(NotFoundError):
            await service.update_scoring_run(uuid.uuid4(), status="failed")

    async def test_record_predictions_missing_run_raises_not_found(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        with pytest.raises(NotFoundError):
            await service.record_predictions(
                uuid.uuid4(),
                [
                    PredictionWrite(
                        model="churn", customer_id="C-100", label="Will Churn", score=0.9
                    )
                ],
            )

    async def test_list_orders_most_recent_first(
        self,
        service: SqlAlchemyDataService,
        seeded: None,
        session: AsyncSession,
    ) -> None:
        oldest = await service.create_scoring_run()
        middle = await service.create_scoring_run()
        newest = await service.create_scoring_run()
        for run, hour in ((oldest, 10), (middle, 11), (newest, 12)):
            await session.execute(
                sa.update(ScoringRun)
                .where(ScoringRun.id == run.run_id)
                .values(created_at=datetime(2026, 1, 1, hour, 0, 0))
            )
        await session.flush()
        listed = await service.list_scoring_runs()
        assert [run.run_id for run in listed] == [
            newest.run_id,
            middle.run_id,
            oldest.run_id,
        ]

    async def test_predictions_upsert_replaces_never_duplicates(
        self,
        service: SqlAlchemyDataService,
        seeded: None,
    ) -> None:
        run = await service.create_scoring_run()
        await service.update_scoring_run(run.run_id, status="completed", finished=True)
        first = await service.record_predictions(
            run.run_id,
            [
                PredictionWrite(model="churn", customer_id="C-100", label="Will Churn", score=0.9),
                PredictionWrite(
                    model="churn",
                    customer_id="C-200",
                    label="Will Not Churn",
                    score=0.2,
                ),
            ],
        )
        assert first == 2
        replaced = await service.record_predictions(
            run.run_id,
            [
                PredictionWrite(
                    model="churn",
                    customer_id="C-100",
                    label="Will Not Churn",
                    score=0.3,
                )
            ],
        )
        assert replaced == 1
        metrics = await service.get_metrics_summary()
        assert metrics.overall_churn_rate == pytest.approx(0.0)
        assert metrics.customers_scored == 2

    async def test_duplicate_keys_within_one_call_write_one_row(
        self,
        service: SqlAlchemyDataService,
        seeded: None,
        session: AsyncSession,
    ) -> None:
        run = await service.create_scoring_run()
        written = await service.record_predictions(
            run.run_id,
            [
                PredictionWrite(model="qoe", customer_id="C-100", label="QoE", score=0.5),
                PredictionWrite(model="qoe", customer_id="C-100", label="QoE", score=0.9),
            ],
        )
        assert written == 2
        rows = (
            await session.scalars(
                sa.select(Prediction).where(
                    Prediction.run_id == run.run_id, Prediction.model == "qoe"
                )
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].score == 0.9


class TestChatPersistence:
    async def test_created_session_has_no_title_and_stamps(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        chat = await service.create_chat_session()
        assert chat.title is None
        assert chat.created_at is not None
        assert chat.updated_at is not None

    async def test_get_missing_session_returns_none(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        assert await service.get_chat_session(uuid.uuid4()) is None

    async def test_append_assigns_monotonic_positions_across_calls(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        chat = await service.create_chat_session()
        first = await service.append_chat_messages(
            chat.session_id,
            [
                ChatMessageWrite(role="user", content="hello"),
                ChatMessageWrite(role="assistant", content="hi"),
            ],
        )
        second = await service.append_chat_messages(
            chat.session_id,
            [ChatMessageWrite(role="tool", content="{}", tool_name="fetch_customer_data")],
        )
        assert [message.position for message in first] == [1, 2]
        assert [message.position for message in second] == [3]
        assert second[0].tool_name == "fetch_customer_data"
        listed = await service.list_chat_messages(chat.session_id)
        assert [message.role for message in listed] == ["user", "assistant", "tool"]
        assert [message.position for message in listed] == [1, 2, 3]

    async def test_append_to_missing_session_raises_not_found(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        with pytest.raises(NotFoundError):
            await service.append_chat_messages(
                uuid.uuid4(), [ChatMessageWrite(role="user", content="hello")]
            )

    async def test_list_messages_of_missing_session_is_empty(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        assert await service.list_chat_messages(uuid.uuid4()) == []

    async def test_list_sessions_orders_most_recent_first(
        self,
        service: SqlAlchemyDataService,
        seeded: None,
        session: AsyncSession,
    ) -> None:
        oldest = await service.create_chat_session()
        newest = await service.create_chat_session()
        await session.execute(
            sa.update(ChatSession)
            .where(ChatSession.id == oldest.session_id)
            .values(created_at=datetime(2026, 1, 1, 10, 0, 0))
        )
        await session.execute(
            sa.update(ChatSession)
            .where(ChatSession.id == newest.session_id)
            .values(created_at=datetime(2026, 1, 1, 11, 0, 0))
        )
        await session.flush()
        listed = await service.list_chat_sessions()
        assert [chat.session_id for chat in listed] == [
            newest.session_id,
            oldest.session_id,
        ]


class TestRestartPersistence:
    async def test_run_state_and_predictions_survive_a_process_restart(
        self,
        db_path: Path,
        engine: AsyncEngine,
        session_factory: async_sessionmaker[AsyncSession],
        seeded: None,
    ) -> None:
        async with session_factory() as session:
            service = SqlAlchemyDataService(session, engine=engine)
            run = await service.create_scoring_run()
            await service.update_scoring_run(
                run.run_id, status="processing", total_customers=4, processed_customers=2
            )
            await service.record_predictions(run.run_id, BATTERY_PREDICTIONS[:2])
            await session.commit()

        # A fresh engine, session factory and service over the same file
        # simulate a backend restart (ac-5).
        restart_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        try:
            restart_factory = async_sessionmaker(
                restart_engine, expire_on_commit=False, autoflush=False
            )
            async with restart_factory() as session:
                service = SqlAlchemyDataService(session, engine=restart_engine)
                restored = await service.get_scoring_run(run.run_id)
                assert restored is not None
                assert restored.status == "processing"
                assert restored.total_customers == 4
                assert restored.processed_customers == 2
                listed = await service.list_scoring_runs()
                assert [entry.run_id for entry in listed] == [run.run_id]
                await session.rollback()
        finally:
            await restart_engine.dispose()


class TestClosedSessionAccess:
    async def test_every_declared_dto_field_is_plain_data_after_close(
        self,
        engine: AsyncEngine,
        session_factory: async_sessionmaker[AsyncSession],
        seeded: None,
    ) -> None:
        async with session_factory() as session:
            service = SqlAlchemyDataService(session, engine=engine)
            customers = await service.fetch_customers(["C-100", "C-200", "C-500"])
            churn = await service.fetch_churn_features(["C-500"])
            locations = await service.fetch_customer_locations(["C-100"])
            transactions = await service.fetch_transactions_by_customer(["C-100"])
            run = await service.create_scoring_run()
            chat = await service.create_chat_session()
            messages = await service.append_chat_messages(
                chat.session_id,
                [
                    ChatMessageWrite(role="user", content="hello"),
                    ChatMessageWrite(role="tool", content="{}", tool_name="fetch_customer_data"),
                ],
            )
            await session.commit()

        # The session context is closed: reading any declared field must be
        # plain data — a lazy load would raise MissingGreenlet (ac-6).
        materialized: list[tuple[Sequence[object], type[BaseModel]]] = [
            (customers, CustomerRecord),
            (churn, ChurnFeaturesRecord),
            (locations, CustomerLocationRecord),
            (transactions, TransactionRecord),
            ([run], ScoringRunRecord),
            ([chat], ChatSessionRecord),
            (messages, ChatMessageRecord),
        ]
        for records, model in materialized:
            for record in records:
                for name in model.model_fields:
                    getattr(record, name)
        assert customers[0].CustomerID == "C-100"
        assert [message.position for message in messages] == [1, 2]
        assert run.status == "pending"


class TestHealthCheck:
    async def test_healthy_database_returns_true(
        self, service: SqlAlchemyDataService, seeded: None
    ) -> None:
        assert await service.health_check() is True

    async def test_black_holed_database_fails_within_the_bound(self, session: AsyncSession) -> None:
        service = SqlAlchemyDataService(
            session,
            engine=cast(AsyncEngine, BlackHoleEngine()),
            statement_timeout_ms=200,
        )
        result = await asyncio.wait_for(service.health_check(), timeout=5.0)
        assert result is False


class TestGetDb:
    async def test_commits_on_clean_exit_and_rolls_back_on_error(
        self, engine: AsyncEngine, seeded: None
    ) -> None:
        set_database_manager(DatabaseManager(engine=engine))
        request_scope = contextlib.asynccontextmanager(get_db)
        try:
            async with request_scope() as session:
                service = SqlAlchemyDataService(session)
                run = await service.create_scoring_run()
                committed_id = run.run_id
            async with request_scope() as session:
                service = SqlAlchemyDataService(session)
                assert await service.get_scoring_run(committed_id) is not None
            rolled_back_id: uuid.UUID | None = None
            with pytest.raises(RuntimeError):
                async with request_scope() as session:
                    service = SqlAlchemyDataService(session)
                    failed = await service.create_scoring_run()
                    rolled_back_id = failed.run_id
                    raise RuntimeError("request failed")
            assert rolled_back_id is not None
            async with request_scope() as session:
                service = SqlAlchemyDataService(session)
                assert await service.get_scoring_run(rolled_back_id) is None
        finally:
            set_database_manager(None)


class TestWaitForMigration:
    async def test_returns_once_the_head_matches(
        self, run_migrations: Callable[[Path], None], tmp_path: Path
    ) -> None:
        db_path = tmp_path / "migrated.db"
        run_migrations(db_path)
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        try:
            manager = DatabaseManager(engine=engine)
            await manager.wait_for_migration("001", timeout=5.0)
        finally:
            await engine.dispose()

    async def test_times_out_as_upstream_unavailable_without_schema(
        self, engine: AsyncEngine
    ) -> None:
        # The engine fixture creates the schema from the models only — no
        # alembic_version stamp, so the gate never sees the expected head.
        manager = DatabaseManager(engine=engine)
        with pytest.raises(UpstreamUnavailableError) as excinfo:
            await manager.wait_for_migration("001", timeout=0.3)
        assert excinfo.value.dependency == UpstreamDependency.DATABASE

    async def test_version_mismatch_raises_internal_error(
        self, run_migrations: Callable[[Path], None], tmp_path: Path
    ) -> None:
        db_path = tmp_path / "migrated.db"
        run_migrations(db_path)
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        try:
            async with engine.begin() as connection:
                await connection.execute(sa.text("UPDATE alembic_version SET version_num = '000'"))
            manager = DatabaseManager(engine=engine)
            with pytest.raises(InternalError) as excinfo:
                await manager.wait_for_migration("001", timeout=0.4)
            message = str(excinfo.value)
            assert "000" in message and "001" in message
        finally:
            await engine.dispose()


class _FailingSession:
    """A session stand-in whose every query fails at the DBAPI level."""

    async def scalars(self, *args: object, **kwargs: object) -> NoReturn:
        raise sa.exc.OperationalError("SELECT 1", {}, RuntimeError("connection refused"))


class TestErrorTranslation:
    async def test_dbapi_failure_maps_to_upstream_unavailable(self, engine: AsyncEngine) -> None:
        service = SqlAlchemyDataService(cast(AsyncSession, _FailingSession()), engine=engine)
        with pytest.raises(UpstreamUnavailableError) as excinfo:
            await service.list_scoring_runs()
        assert excinfo.value.dependency == UpstreamDependency.DATABASE


class TestPublicSurface:
    def test_orm_models_never_appear_in_the_public_api(self) -> None:
        import data as data_package

        for name in (
            "Base",
            "Customer",
            "Transaction",
            "ChatSession",
            "ChatMessage",
            "ScoringRun",
            "Prediction",
            "SeedMarker",
        ):
            assert not hasattr(data_package, name), name


def _customer_key(record: CustomerRecord) -> tuple[str, str]:
    """Fetch observations assume fully populated records."""
    assert record.CustomerID is not None
    assert record.BillingCycleStart is not None
    return (record.CustomerID, record.BillingCycleStart.isoformat())


async def _battery(make_service: Callable[[], DataService]) -> dict[str, object]:
    """Drive one service through the contract's behaviours and observe.

    Observations exclude server-assigned ids and timestamps; everything
    else — ordering, upsert counts, metric numbers, positions — must be
    identical between the provider and the fake.
    """
    service = make_service()
    observations: dict[str, object] = {}
    observations["fetch_customers"] = [
        _customer_key(r)
        for r in await service.fetch_customers(["C-300", "C-100", "C-100", "C-999"])
    ]
    observations["fetch_customers_projection"] = [
        r.model_dump()
        for r in await service.fetch_customers(["C-200"], fields=["region", "plan_type"])
    ]
    observations["search_region"] = [
        _customer_key(r)
        for r in await service.search_customers(CustomerFilters(region="region-01"))
    ]
    observations["search_plan_type"] = [
        r.CustomerID for r in await service.search_customers(CustomerFilters(plan_type="Prepaid"))
    ]
    observations["search_churn_label"] = [
        r.CustomerID for r in await service.search_customers(CustomerFilters(churn_label=1))
    ]
    observations["search_limit"] = [
        r.CustomerID
        for r in await service.search_customers(CustomerFilters(region="region-01"), limit=3)
    ]
    observations["churn_features"] = [
        (
            f.CustomerID,
            f.BillingCycleStart.isoformat(),
            f.PaymentStatus,
            f.TotalBillAmount,
        )
        for f in await service.fetch_churn_features(["C-500", "C-100", "C-999"])
    ]
    observations["locations"] = [
        loc.region for loc in await service.fetch_customer_locations(["C-400", "C-100"])
    ]
    observations["transactions_by_customer"] = [
        (t.customer_id, t.id, t.Fraud)
        for t in await service.fetch_transactions_by_customer(["C-300", "C-100"])
    ]
    observations["transactions_by_id"] = [
        (t.id, t.customer_id) for t in await service.fetch_transactions([4, 1, 99])
    ]

    run = await service.create_scoring_run()
    observations["run_created"] = run.model_dump(exclude={"run_id", "created_at"})
    await service.update_scoring_run(
        run.run_id, status="processing", total_customers=4, processed_customers=2
    )
    observations["predictions_written"] = await service.record_predictions(
        run.run_id, BATTERY_PREDICTIONS
    )
    observations["predictions_rewritten"] = await service.record_predictions(
        run.run_id, BATTERY_PREDICTIONS[:2]
    )
    await service.update_scoring_run(
        run.run_id,
        status="completed",
        processed_customers=4,
        failed_customers=1,
        finished=True,
    )
    restored = await service.get_scoring_run(run.run_id)
    assert restored is not None
    observations["run_final"] = restored.model_dump(
        exclude={"run_id", "created_at", "started_at", "finished_at"}
    )
    metrics = await service.get_metrics_summary()
    observations["metrics"] = metrics.model_dump(exclude={"generated_at", "run_id"})
    observations["run_listing_count"] = len(await service.list_scoring_runs())

    chat = await service.create_chat_session()
    first = await service.append_chat_messages(
        chat.session_id,
        [
            ChatMessageWrite(role="user", content="hello"),
            ChatMessageWrite(role="assistant", content="hi"),
        ],
    )
    second = await service.append_chat_messages(
        chat.session_id,
        [ChatMessageWrite(role="tool", content="{}", tool_name="fetch_customer_data")],
    )
    observations["chat_positions"] = [message.position for message in first + second]
    observations["chat_listing"] = [
        (message.position, message.role, message.content)
        for message in await service.list_chat_messages(chat.session_id)
    ]
    observations["chat_missing_session"] = await service.get_chat_session(uuid.uuid4()) is None
    observations["chat_messages_of_missing_session"] = (
        await service.list_chat_messages(uuid.uuid4()) == []
    )
    try:
        await service.append_chat_messages(
            uuid.uuid4(), [ChatMessageWrite(role="user", content="x")]
        )
    except NotFoundError:
        observations["chat_append_missing"] = "not-found"
    return observations


class TestProtocolConformance:
    def test_provider_satisfies_the_protocol(self, service: SqlAlchemyDataService) -> None:
        assert isinstance(service, DataService)

    def test_fake_satisfies_the_protocol(self) -> None:
        assert isinstance(InMemoryDataService(), DataService)

    async def test_fake_matches_provider_across_the_contract_battery(
        self,
        session: AsyncSession,
        engine: AsyncEngine,
        seeded: None,
        customer_records: list[CustomerRecord],
        transaction_records: list[TransactionRecord],
    ) -> None:
        provider = await _battery(lambda: SqlAlchemyDataService(session, engine=engine))
        fake = InMemoryDataService()
        fake.seed_customers(customer_records)
        fake.seed_transactions(transaction_records)
        mirrored = await _battery(lambda: fake)
        assert provider == mirrored
