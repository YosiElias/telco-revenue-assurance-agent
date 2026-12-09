"""The ``DataService`` protocol, its SQLAlchemy provider, and error mapping.

The provider takes an *injected* ``AsyncSession`` and never creates, commits
or closes a session of its own — request paths (``get_db()``) and background
scoring-worker contexts (``async with manager.session()``) own the
transaction. That is what lets one package serve both consumers.

Reads are chunked (bounded ``IN`` lists, order-preserving, every row exactly
once), aggregates are SQL-side (``func.count/sum/avg`` + ``group_by``), and
writes are idempotent per their natural keys. Database availability failures
surface as :class:`~common.errors.UpstreamUnavailableError` (dependency
``database``); unknown field or filter names raise
:class:`~common.errors.ValidationError` before any SQL runs.
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable, Coroutine, Iterator, Sequence
from datetime import UTC, datetime
from typing import (
    Any,
    Literal,
    NamedTuple,
    ParamSpec,
    Protocol,
    TypeVar,
    cast,
    runtime_checkable,
)
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import load_only

from common.errors import (
    NotFoundError,
    QuickstartError,
    UpstreamDependency,
    UpstreamUnavailableError,
    ValidationError,
)
from data.database import (
    DEFAULT_STATEMENT_TIMEOUT_MS,
    get_database_manager,
    select_one_probe,
)
from data.filters import (
    CustomerFilters,
    build_customer_clauses,
    dedupe,
    latest_customer_subquery,
    latest_cycle_subquery,
)
from data.models import (
    ChatMessage,
    ChatSession,
    Customer,
    Prediction,
    ScoringRun,
    Transaction,
)
from data.records import (
    ChatMessageRecord,
    ChatMessageWrite,
    ChatSessionRecord,
    ChurnFeaturesRecord,
    CustomerLocationRecord,
    CustomerRecord,
    MetricsSummary,
    PredictionWrite,
    RegionQoe,
    ScoringRunRecord,
    ScoringStatus,
    TransactionRecord,
)

DEFAULT_CHUNK_SIZE = 500

CUSTOMER_FIELD_NAMES: frozenset[str] = frozenset(CustomerRecord.model_fields)
CUSTOMER_ALL_FIELDS: tuple[str, ...] = tuple(CustomerRecord.model_fields)
TRANSACTION_FIELD_NAMES: frozenset[str] = frozenset(TransactionRecord.model_fields)
TRANSACTION_ALL_FIELDS: tuple[str, ...] = tuple(TransactionRecord.model_fields)


@runtime_checkable
class DataService(Protocol):
    """The frozen public surface (contracts/data-api.md §3).

    The SQLAlchemy provider and the shipped in-memory fake both satisfy this
    protocol; consumers depend on it, never on a concrete class.
    """

    async def health_check(self) -> bool:
        """SELECT 1 via engine.begin(), bounded by the statement timeout.

        Returns False (never hangs) when the database is unreachable.
        """
        ...

    async def fetch_customers(
        self, customer_ids: Sequence[str], fields: Sequence[str] | None = None
    ) -> list[CustomerRecord]:
        """Return every billing-cycle row of the given customers.

        Rows are ordered by input ID order then BillingCycleStart ascending;
        every matching row exactly once; unknown IDs simply absent.
        """
        ...

    async def search_customers(
        self,
        filters: CustomerFilters,
        fields: Sequence[str] | None = None,
        limit: int | None = None,
    ) -> list[CustomerRecord]:
        """Fetch customers by structured filters.

        ``limit`` caps rows (SQL LIMIT) after ordering by CustomerID,
        BillingCycleStart.
        """
        ...

    async def fetch_transactions(
        self, transaction_ids: Sequence[int], fields: Sequence[str] | None = None
    ) -> list[TransactionRecord]:
        """Return transactions by id, in input ID order.

        Every matching row exactly once; unknown IDs simply absent (the
        consumer aligns by id).
        """
        ...

    async def fetch_transactions_by_customer(
        self, customer_ids: Sequence[str], fields: Sequence[str] | None = None
    ) -> list[TransactionRecord]:
        """Return all transactions of the given customers.

        Ordered by input customer order, then transaction id ascending.
        """
        ...

    async def fetch_churn_features(self, customer_ids: Sequence[str]) -> list[ChurnFeaturesRecord]:
        """Return the latest-cycle-per-customer churn projection.

        Max BillingCycleStart per CustomerID (tie-break: lowest surrogate
        id); exactly one row per requested customer that exists.
        """
        ...

    async def fetch_customer_locations(
        self, customer_ids: Sequence[str]
    ) -> list[CustomerLocationRecord]:
        """Return per-customer QoE inputs in input ID order.

        Absent customers are omitted.
        """
        ...

    async def get_metrics_summary(self) -> MetricsSummary:
        """Return the dashboard metrics of the latest completed run."""
        ...

    async def create_scoring_run(self) -> ScoringRunRecord:
        """Create a scoring run (pending, zero counters)."""
        ...

    async def update_scoring_run(
        self,
        run_id: UUID,
        *,
        status: ScoringStatus | None = None,
        total_customers: int | None = None,
        processed_customers: int | None = None,
        failed_customers: int | None = None,
        error: str | None = None,
        finished: bool = False,
    ) -> ScoringRunRecord:
        """Update the persisted run state and progress (partial)."""
        ...

    async def get_scoring_run(self, run_id: UUID) -> ScoringRunRecord | None:
        """Return one scoring run, or None when the id is unknown."""
        ...

    async def list_scoring_runs(self) -> list[ScoringRunRecord]:
        """Return scoring runs, most recent first."""
        ...

    async def record_predictions(self, run_id: UUID, predictions: Sequence[PredictionWrite]) -> int:
        """Upsert prediction rows idempotently; return rows written."""
        ...

    async def create_chat_session(self) -> ChatSessionRecord:
        """Create an empty chat session."""
        ...

    async def get_chat_session(self, session_id: UUID) -> ChatSessionRecord | None:
        """Return one chat session, or None when the id is unknown."""
        ...

    async def list_chat_sessions(self) -> list[ChatSessionRecord]:
        """Return chat sessions, most recent first."""
        ...

    async def append_chat_messages(
        self, session_id: UUID, messages: Sequence[ChatMessageWrite]
    ) -> list[ChatMessageRecord]:
        """Append messages; raises NotFoundError on an unknown session."""
        ...

    async def list_chat_messages(self, session_id: UUID) -> list[ChatMessageRecord]:
        """Return one session's messages in append order."""
        ...


# Old-style ParamSpec/TypeVar rather than PEP 695 syntax: the pinned mypy
# release does not resolve PEP 695 ParamSpecs through nested functions here.
P = ParamSpec("P")
R = TypeVar("R")


def _translate_db_errors(  # noqa: UP047 — mypy cannot check the PEP 695 form
    fn: Callable[P, Awaitable[R]],
) -> Callable[P, Coroutine[Any, Any, R]]:
    """Map database availability failures onto the error contract.

    Connection failures, statement timeouts and pool-acquisition timeouts
    become ``UpstreamUnavailableError`` (dependency ``database``) so the
    backend can answer 503 without knowing SQLAlchemy; application errors
    (validation, not-found) pass through untouched. The wrapper stays an
    ``async def`` (a Coroutine, not a bare Awaitable) so the decorated
    methods still satisfy the protocol's ``async def`` signatures.
    """

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await fn(*args, **kwargs)
        except QuickstartError:
            raise
        except (
            sa.exc.OperationalError,
            sa.exc.InterfaceError,
            sa.exc.TimeoutError,
        ) as exc:
            raise UpstreamUnavailableError(
                UpstreamDependency.DATABASE,
                f"database operation failed ({exc.__class__.__name__})",
            ) from exc

    return wrapper


def _chunked[T](items: Sequence[T], size: int) -> Iterator[list[T]]:
    for start in range(0, len(items), size):
        yield list(items[start : start + size])


class _RunCounts(NamedTuple):
    customers_scored: int
    transactions_scored: int
    overall_churn_rate: float | None
    fraud_count: int


class SqlAlchemyDataService:
    """The provider: an injected session plus (for the health probe) an engine.

    ``engine`` defaults to the process manager's engine; tests and alternate
    deployments inject their own. ``chunk_size`` bounds every ``IN`` list.
    """

    def __init__(
        self,
        session: AsyncSession,
        *,
        engine: AsyncEngine | None = None,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        statement_timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
    ) -> None:
        """Bind the service to a caller-owned session (plus probe engine)."""
        self._session = session
        self._engine = engine
        self._chunk_size = chunk_size
        self._statement_timeout_ms = statement_timeout_ms

    # -- health ------------------------------------------------------------

    async def health_check(self) -> bool:
        """Probe the engine with a bounded SELECT 1 (see the protocol)."""
        return await select_one_probe(self.probe_engine, self._statement_timeout_ms / 1000.0)

    @property
    def probe_engine(self) -> AsyncEngine:
        """The engine the health probe targets (injected, else the manager's)."""
        if self._engine is not None:
            return self._engine
        return get_database_manager().engine

    # -- fetches (read-only, chunked, order-preserving) ----------------------

    @_translate_db_errors
    async def fetch_customers(
        self, customer_ids: Sequence[str], fields: Sequence[str] | None = None
    ) -> list[CustomerRecord]:
        """See the protocol: chunked, order-preserving fetch by customer ids."""
        projection = self._validated_fields(fields, CUSTOMER_FIELD_NAMES, "customer")
        unique_ids = dedupe(customer_ids)
        rows_by_customer: dict[str, list[Customer]] = {}
        for chunk in _chunked(unique_ids, self._chunk_size):
            stmt = (
                self._customer_select(projection)
                .where(Customer.CustomerID.in_(chunk))
                .order_by(Customer.BillingCycleStart.asc(), Customer.id.asc())
            )
            for row in (await self._session.scalars(stmt)).all():
                rows_by_customer.setdefault(row.CustomerID, []).append(row)
        return [
            self._customer_record(row, projection)
            for customer_id in unique_ids
            for row in rows_by_customer.get(customer_id, [])
        ]

    @_translate_db_errors
    async def search_customers(
        self,
        filters: CustomerFilters,
        fields: Sequence[str] | None = None,
        limit: int | None = None,
    ) -> list[CustomerRecord]:
        """See the protocol: structured-filter fetch with SQL-side limit."""
        if limit is not None and limit < 0:
            raise ValidationError("limit must be a non-negative integer")
        projection = self._validated_fields(fields, CUSTOMER_FIELD_NAMES, "customer")
        stmt = (
            self._customer_select(projection)
            .where(*build_customer_clauses(filters))
            .order_by(
                Customer.CustomerID.asc(),
                Customer.BillingCycleStart.asc(),
                Customer.id.asc(),
            )
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = (await self._session.scalars(stmt)).all()
        return [self._customer_record(row, projection) for row in rows]

    @_translate_db_errors
    async def fetch_transactions(
        self, transaction_ids: Sequence[int], fields: Sequence[str] | None = None
    ) -> list[TransactionRecord]:
        """See the protocol: fetch transactions by id, input order."""
        projection = self._validated_fields(fields, TRANSACTION_FIELD_NAMES, "transaction")
        unique_ids = list(dict.fromkeys(transaction_ids))
        rows_by_id: dict[int, Transaction] = {}
        for chunk in _chunked(unique_ids, self._chunk_size):
            stmt = self._transaction_select(projection).where(Transaction.id.in_(chunk))
            for row in (await self._session.scalars(stmt)).all():
                rows_by_id[row.id] = row
        return [
            self._transaction_record(rows_by_id[transaction_id], projection)
            for transaction_id in unique_ids
            if transaction_id in rows_by_id
        ]

    @_translate_db_errors
    async def fetch_transactions_by_customer(
        self, customer_ids: Sequence[str], fields: Sequence[str] | None = None
    ) -> list[TransactionRecord]:
        """See the protocol: fetch transactions grouped by customer."""
        projection = self._validated_fields(fields, TRANSACTION_FIELD_NAMES, "transaction")
        unique_ids = dedupe(customer_ids)
        rows_by_customer: dict[str, list[Transaction]] = {}
        for chunk in _chunked(unique_ids, self._chunk_size):
            stmt = (
                self._transaction_select(projection, always_load="customer_id")
                .where(Transaction.customer_id.in_(chunk))
                .order_by(Transaction.id.asc())
            )
            for row in (await self._session.scalars(stmt)).all():
                rows_by_customer.setdefault(row.customer_id, []).append(row)
        return [
            self._transaction_record(row, projection)
            for customer_id in unique_ids
            for row in rows_by_customer.get(customer_id, [])
        ]

    @_translate_db_errors
    async def fetch_churn_features(self, customer_ids: Sequence[str]) -> list[ChurnFeaturesRecord]:
        """See the protocol: latest-cycle-per-customer churn projection."""
        unique_ids = dedupe(customer_ids)
        latest = latest_cycle_subquery()
        columns = (
            latest.c.CustomerID,
            latest.c.BillingCycleStart,
            latest.c.PaymentStatus,
            latest.c.PrimaryIssueType,
            latest.c.SupportChannel,
            latest.c.TotalBillAmount,
            latest.c.CallMinutes,
            latest.c.DataUsageGB,
            latest.c.SMSCount,
            latest.c.InternetSessions,
            latest.c.LateFee,
            latest.c.DiscountsApplied,
            latest.c.SupportInteractionCount,
            latest.c.ResolutionTimeMinutes,
            latest.c.SatisfactionScore,
            latest.c.EscalationFlag,
        )
        latest_by_customer: dict[str, ChurnFeaturesRecord] = {}
        for chunk in _chunked(unique_ids, self._chunk_size):
            stmt = select(*columns).where(latest.c.CustomerID.in_(chunk), latest.c.rn == 1)
            for row in (await self._session.execute(stmt)).all():
                latest_by_customer[row.CustomerID] = ChurnFeaturesRecord(
                    CustomerID=row.CustomerID,
                    BillingCycleStart=row.BillingCycleStart,
                    PaymentStatus=row.PaymentStatus,
                    PrimaryIssueType=row.PrimaryIssueType,
                    SupportChannel=row.SupportChannel,
                    TotalBillAmount=row.TotalBillAmount,
                    CallMinutes=row.CallMinutes,
                    DataUsageGB=row.DataUsageGB,
                    SMSCount=row.SMSCount,
                    InternetSessions=row.InternetSessions,
                    LateFee=row.LateFee,
                    DiscountsApplied=row.DiscountsApplied,
                    SupportInteractionCount=row.SupportInteractionCount,
                    ResolutionTimeMinutes=row.ResolutionTimeMinutes,
                    SatisfactionScore=row.SatisfactionScore,
                    EscalationFlag=row.EscalationFlag,
                )
        return [
            latest_by_customer[customer_id]
            for customer_id in unique_ids
            if customer_id in latest_by_customer
        ]

    @_translate_db_errors
    async def fetch_customer_locations(
        self, customer_ids: Sequence[str]
    ) -> list[CustomerLocationRecord]:
        """See the protocol: per-customer QoE inputs in input order."""
        unique_ids = dedupe(customer_ids)
        location_by_customer: dict[str, CustomerLocationRecord] = {}
        for chunk in _chunked(unique_ids, self._chunk_size):
            stmt = (
                select(
                    Customer.CustomerID,
                    Customer.latitude,
                    Customer.longitude,
                    Customer.season,
                    Customer.weather,
                    Customer.region,
                )
                .where(Customer.CustomerID.in_(chunk))
                .order_by(Customer.id.asc())
            )
            for row in (await self._session.execute(stmt)).all():
                location_by_customer.setdefault(
                    row.CustomerID,
                    CustomerLocationRecord(
                        CustomerID=row.CustomerID,
                        latitude=row.latitude,
                        longitude=row.longitude,
                        season=row.season,
                        weather=row.weather,
                        region=row.region,
                    ),
                )
        return [
            location_by_customer[customer_id]
            for customer_id in unique_ids
            if customer_id in location_by_customer
        ]

    # -- dashboard metrics (SQL-side aggregates) ------------------------------

    @_translate_db_errors
    async def get_metrics_summary(self) -> MetricsSummary:
        """See the protocol: SQL-side aggregates of the latest completed run."""
        generated_at = datetime.now(UTC)
        run_id = await self._latest_completed_run_id()
        if run_id is None:
            return MetricsSummary(
                run_id=None,
                generated_at=generated_at,
                customers_scored=None,
                transactions_scored=None,
                overall_churn_rate=None,
                fraud_count=None,
                avg_qoe_by_region=None,
                worst_region=None,
                revenue_at_risk=None,
                total_revenue_scored=None,
            )
        counts = await self._run_counts(run_id)
        regions = await self._region_qoes(run_id)
        worst_region = await self._worst_region(run_id)
        revenue_at_risk, total_revenue_scored = await self._revenue_sums(run_id)
        return MetricsSummary(
            run_id=run_id,
            generated_at=generated_at,
            customers_scored=counts.customers_scored,
            transactions_scored=counts.transactions_scored,
            overall_churn_rate=counts.overall_churn_rate,
            fraud_count=counts.fraud_count,
            avg_qoe_by_region=regions,
            worst_region=worst_region,
            revenue_at_risk=revenue_at_risk,
            total_revenue_scored=total_revenue_scored,
        )

    async def _latest_completed_run_id(self) -> UUID | None:
        stmt = (
            select(ScoringRun.id)
            .where(ScoringRun.status == "completed")
            .order_by(ScoringRun.created_at.desc(), ScoringRun.id.desc())
            .limit(1)
        )
        return (await self._session.scalars(stmt)).first()

    async def _run_counts(self, run_id: UUID) -> _RunCounts:
        scored_customer = sa.case((Prediction.model.in_(("churn", "qoe")), Prediction.customer_id))
        churn_total = sa.case((Prediction.model == "churn", 1))
        churn_positive = sa.case(
            (sa.and_(Prediction.model == "churn", Prediction.label == "Will Churn"), 1)
        )
        fraud_total = sa.case((Prediction.model == "fraud", 1))
        fraud_positive = sa.case(
            (sa.and_(Prediction.model == "fraud", Prediction.label == "Fraud"), 1)
        )
        stmt = select(
            sa.func.count(sa.distinct(scored_customer)).label("customers_scored"),
            sa.func.count(fraud_total).label("transactions_scored"),
            (
                sa.cast(sa.func.count(churn_positive), sa.Float)
                / sa.func.nullif(sa.func.count(churn_total), 0)
            ).label("overall_churn_rate"),
            sa.func.count(fraud_positive).label("fraud_count"),
        ).where(Prediction.run_id == run_id)
        row = (await self._session.execute(stmt)).one()
        return _RunCounts(
            customers_scored=row.customers_scored,
            transactions_scored=row.transactions_scored,
            overall_churn_rate=row.overall_churn_rate,
            fraud_count=row.fraud_count,
        )

    async def _region_qoes(self, run_id: UUID) -> list[RegionQoe]:
        latest = latest_customer_subquery()
        stmt = (
            select(
                latest.c.region,
                sa.func.avg(Prediction.score).label("avg_qoe"),
                sa.func.count().label("customers_scored"),
            )
            .select_from(Prediction)
            .join(latest, latest.c.CustomerID == Prediction.customer_id)
            .where(Prediction.run_id == run_id, Prediction.model == "qoe")
            .group_by(latest.c.region)
            .order_by(latest.c.region.asc())
        )
        rows = (await self._session.execute(stmt)).all()
        return [
            RegionQoe(
                region=row.region,
                avg_qoe=row.avg_qoe,
                customers_scored=row.customers_scored,
            )
            for row in rows
        ]

    async def _worst_region(self, run_id: UUID) -> str | None:
        latest = latest_customer_subquery()
        stmt = (
            select(latest.c.region)
            .select_from(Prediction)
            .join(latest, latest.c.CustomerID == Prediction.customer_id)
            .where(Prediction.run_id == run_id, Prediction.model == "qoe")
            .group_by(latest.c.region)
            .order_by(sa.func.avg(Prediction.score).asc(), latest.c.region.asc())
            .limit(1)
        )
        return (await self._session.scalars(stmt)).first()

    async def _revenue_sums(self, run_id: UUID) -> tuple[float | None, float | None]:
        latest = latest_customer_subquery()
        churn_positive_ids = (
            select(Prediction.customer_id)
            .where(
                Prediction.run_id == run_id,
                Prediction.model == "churn",
                Prediction.label == "Will Churn",
            )
            .scalar_subquery()
        )
        scored_ids = (
            select(Prediction.customer_id)
            .where(
                Prediction.run_id == run_id,
                Prediction.model.in_(("churn", "qoe")),
            )
            .scalar_subquery()
        )
        at_risk_weight = sa.case(
            (latest.c.CustomerID.in_(churn_positive_ids), latest.c.dollar_weight)
        )
        stmt = select(
            sa.func.sum(at_risk_weight).label("revenue_at_risk"),
            sa.func.sum(latest.c.dollar_weight).label("total_revenue_scored"),
        ).where(latest.c.CustomerID.in_(scored_ids))
        row = (await self._session.execute(stmt)).one()
        return row.revenue_at_risk, row.total_revenue_scored

    # -- scoring persistence (idempotent per run id) ---------------------------

    @_translate_db_errors
    async def create_scoring_run(self) -> ScoringRunRecord:
        """See the protocol: create a pending scoring run."""
        run = ScoringRun(status="pending")
        self._session.add(run)
        await self._session.flush()
        return self._run_record(run)

    @_translate_db_errors
    async def update_scoring_run(
        self,
        run_id: UUID,
        *,
        status: ScoringStatus | None = None,
        total_customers: int | None = None,
        processed_customers: int | None = None,
        failed_customers: int | None = None,
        error: str | None = None,
        finished: bool = False,
    ) -> ScoringRunRecord:
        """Partial update of persisted state/progress; survives restarts.

        ``None`` means "leave unchanged" for every keyword argument;
        ``finished=True`` stamps ``finished_at`` with the current time.
        """
        run = await self._get_scoring_run(run_id)
        if status is not None:
            run.status = status
        if total_customers is not None:
            run.total_customers = total_customers
        if processed_customers is not None:
            run.processed_customers = processed_customers
        if failed_customers is not None:
            run.failed_customers = failed_customers
        if error is not None:
            run.error = error
        if finished:
            run.finished_at = datetime.now(UTC)
        await self._session.flush()
        return self._run_record(run)

    @_translate_db_errors
    async def get_scoring_run(self, run_id: UUID) -> ScoringRunRecord | None:
        """See the protocol: one scoring run, or None when unknown."""
        run = (
            await self._session.scalars(select(ScoringRun).where(ScoringRun.id == run_id))
        ).first()
        return None if run is None else self._run_record(run)

    @_translate_db_errors
    async def list_scoring_runs(self) -> list[ScoringRunRecord]:
        """Most recent first (created_at descending, id as deterministic tiebreak)."""
        stmt = select(ScoringRun).order_by(ScoringRun.created_at.desc(), ScoringRun.id.desc())
        runs = (await self._session.scalars(stmt)).all()
        return [self._run_record(run) for run in runs]

    @_translate_db_errors
    async def record_predictions(self, run_id: UUID, predictions: Sequence[PredictionWrite]) -> int:
        """Upsert keyed by (run_id, model, customer_id, transaction_id).

        Re-writing the same key replaces the row, never duplicates. Returns
        the number of prediction rows written (inserts plus replacements).
        """
        await self._get_scoring_run(run_id)
        written = 0
        for chunk in _chunked(list(predictions), self._chunk_size):
            existing_rows = (
                await self._session.scalars(
                    select(Prediction).where(
                        Prediction.run_id == run_id,
                        Prediction.customer_id.in_(
                            {prediction.customer_id for prediction in chunk}
                        ),
                    )
                )
            ).all()
            rows_by_key = {
                (row.model, row.customer_id, row.transaction_id): row for row in existing_rows
            }
            for prediction in chunk:
                key = (
                    prediction.model,
                    prediction.customer_id,
                    prediction.transaction_id,
                )
                row = rows_by_key.get(key)
                if row is None:
                    row = Prediction(
                        run_id=run_id,
                        model=prediction.model,
                        customer_id=prediction.customer_id,
                        transaction_id=prediction.transaction_id,
                        label=prediction.label,
                        score=prediction.score,
                    )
                    self._session.add(row)
                    rows_by_key[key] = row
                else:
                    row.label = prediction.label
                    row.score = prediction.score
                written += 1
        await self._session.flush()
        return written

    # -- chat persistence (append-only) ----------------------------------------

    @_translate_db_errors
    async def create_chat_session(self) -> ChatSessionRecord:
        """See the protocol: create an empty chat session."""
        chat_session = ChatSession()
        self._session.add(chat_session)
        await self._session.flush()
        return self._session_record(chat_session)

    @_translate_db_errors
    async def get_chat_session(self, session_id: UUID) -> ChatSessionRecord | None:
        """See the protocol: one chat session, or None when unknown."""
        chat_session = (
            await self._session.scalars(select(ChatSession).where(ChatSession.id == session_id))
        ).first()
        return None if chat_session is None else self._session_record(chat_session)

    @_translate_db_errors
    async def list_chat_sessions(self) -> list[ChatSessionRecord]:
        """Most recent first (created_at descending, id as deterministic tiebreak)."""
        stmt = select(ChatSession).order_by(ChatSession.created_at.desc(), ChatSession.id.desc())
        sessions = (await self._session.scalars(stmt)).all()
        return [self._session_record(chat_session) for chat_session in sessions]

    @_translate_db_errors
    async def append_chat_messages(
        self, session_id: UUID, messages: Sequence[ChatMessageWrite]
    ) -> list[ChatMessageRecord]:
        """Append in list order; positions 1-based monotonic per session.

        Raises :class:`~common.errors.NotFoundError` when the session does
        not exist so the backend maps it to 404 NOT_FOUND (reads return None
        instead; only this appending write raises).
        """
        chat_session = (
            await self._session.scalars(select(ChatSession).where(ChatSession.id == session_id))
        ).first()
        if chat_session is None:
            raise NotFoundError(f"no chat session with id {session_id}")
        current_max = (
            await self._session.scalars(
                select(sa.func.max(ChatMessage.position)).where(
                    ChatMessage.session_id == session_id
                )
            )
        ).one()
        next_position = (current_max or 0) + 1
        rows = [
            ChatMessage(
                session_id=session_id,
                position=next_position + offset,
                role=message.role,
                content=message.content,
                tool_name=message.tool_name,
            )
            for offset, message in enumerate(messages)
        ]
        self._session.add_all(rows)
        chat_session.updated_at = datetime.now(UTC)
        await self._session.flush()
        return [self._message_record(row) for row in rows]

    @_translate_db_errors
    async def list_chat_messages(self, session_id: UUID) -> list[ChatMessageRecord]:
        """Append order (position ascending); an unknown session yields []."""
        stmt = (
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.position.asc())
        )
        rows = (await self._session.scalars(stmt)).all()
        return [self._message_record(row) for row in rows]

    # -- internals -----------------------------------------------------------

    async def _get_scoring_run(self, run_id: UUID) -> ScoringRun:
        run = (
            await self._session.scalars(select(ScoringRun).where(ScoringRun.id == run_id))
        ).first()
        if run is None:
            raise NotFoundError(f"no scoring run with id {run_id}")
        return run

    def _validated_fields(
        self,
        fields: Sequence[str] | None,
        allowed: frozenset[str],
        record_name: str,
    ) -> tuple[str, ...] | None:
        """Resolve a field projection against the whitelist, before any SQL."""
        if fields is None:
            return None
        requested = list(dict.fromkeys(fields))
        unknown = [name for name in requested if name not in allowed]
        if unknown:
            raise ValidationError(
                f"unknown {record_name} field(s): {', '.join(sorted(unknown))}; "
                f"allowed fields: {', '.join(sorted(allowed))}"
            )
        return tuple(requested)

    def _customer_select(self, projection: tuple[str, ...] | None) -> sa.Select[Customer]:
        stmt = select(Customer)
        if projection is not None:
            # CustomerID is always loaded: it keys the order-preserving assembly.
            names = list(dict.fromkeys(("CustomerID", *projection)))
            stmt = stmt.options(load_only(*(getattr(Customer, name) for name in names)))
        return stmt

    def _transaction_select(
        self,
        projection: tuple[str, ...] | None,
        *,
        always_load: str = "id",
    ) -> sa.Select[Transaction]:
        stmt = select(Transaction)
        if projection is not None:
            # id (or customer_id) is always loaded: it keys the assembly.
            names = list(dict.fromkeys((always_load, *projection)))
            stmt = stmt.options(load_only(*(getattr(Transaction, name) for name in names)))
        return stmt

    def _customer_record(self, row: Customer, projection: tuple[str, ...] | None) -> CustomerRecord:
        names = projection if projection is not None else CUSTOMER_ALL_FIELDS
        return CustomerRecord(**{name: getattr(row, name) for name in names})

    def _transaction_record(
        self, row: Transaction, projection: tuple[str, ...] | None
    ) -> TransactionRecord:
        names = projection if projection is not None else TRANSACTION_ALL_FIELDS
        return TransactionRecord(**{name: getattr(row, name) for name in names})

    def _run_record(self, run: ScoringRun) -> ScoringRunRecord:
        return ScoringRunRecord(
            run_id=run.id,
            status=cast(ScoringStatus, run.status),
            created_at=run.created_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
            total_customers=run.total_customers,
            processed_customers=run.processed_customers,
            failed_customers=run.failed_customers,
            error=run.error,
        )

    def _session_record(self, chat_session: ChatSession) -> ChatSessionRecord:
        return ChatSessionRecord(
            session_id=chat_session.id,
            title=chat_session.title,
            created_at=chat_session.created_at,
            updated_at=chat_session.updated_at,
        )

    def _message_record(self, row: ChatMessage) -> ChatMessageRecord:
        return ChatMessageRecord(
            message_id=row.id,
            session_id=row.session_id,
            position=row.position,
            role=cast(Literal["user", "assistant", "tool"], row.role),
            content=row.content,
            tool_name=row.tool_name,
            created_at=row.created_at,
        )
