"""The shipped in-memory fake of the ``DataService`` protocol.

``packages/predictions`` and ``packages/api`` run their suites against this
fake (plus a Protocol conformance test in each consumer), so no consumer test
requires a live PostgreSQL. The fake mirrors the provider's documented
semantics — ordering, chunk-independent "every row exactly once", latest-cycle
projections, idempotent upserts, NotFoundError on the appending write — with
plain Python state; it computes the same metric definitions in memory.

Seeding (the generator's job in production, the test's job here) goes through
``seed_customers`` / ``seed_transactions``, which are deliberately outside the
protocol: no consumer writes customer or transaction rows through data-api.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from common.errors import NotFoundError
from data.filters import CustomerFilters, dedupe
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

PredictionKey = tuple[UUID, str, str, int]
ProjectedRecord = CustomerRecord | TransactionRecord


def _projection[T: ProjectedRecord](record: T, fields: Sequence[str] | None) -> T:
    """Copy a record under a ``fields`` projection (unselected fields None)."""

    def copy(update: dict[str, None] | None = None) -> T:
        # model_copy is typed as Self; through the union bound mypy widens
        # it, so the copy is cast back to the concrete record type.
        return cast("T", record.model_copy(update=update))

    if fields is None:
        return copy()
    return copy({name: None for name in type(record).model_fields if name not in set(fields)})


class InMemoryDataService:
    """An in-memory ``DataService``; seed it, then exercise consumers."""

    def __init__(self) -> None:
        """Start empty; seed customers and transactions for tests."""
        self._customers: list[CustomerRecord] = []
        self._transactions: list[TransactionRecord] = []
        self._chat_sessions: dict[UUID, ChatSessionRecord] = {}
        self._chat_messages: dict[UUID, list[ChatMessageRecord]] = {}
        self._scoring_runs: dict[UUID, ScoringRunRecord] = {}
        self._predictions: dict[PredictionKey, PredictionWrite] = {}

    # -- seeding (outside the protocol, test-only) ----------------------------

    def seed_customers(self, records: Sequence[CustomerRecord]) -> None:
        """Load customer billing-cycle rows (the generator's job)."""
        self._customers.extend(record.model_copy() for record in records)

    def seed_transactions(self, records: Sequence[TransactionRecord]) -> None:
        """Load transaction rows (the generator's job in production)."""
        self._transactions.extend(record.model_copy() for record in records)

    # -- health ------------------------------------------------------------

    async def health_check(self) -> bool:
        """Report True: an in-memory store is always reachable."""
        return True

    # -- fetches (read-only, order-preserving) ---------------------------------

    async def fetch_customers(
        self, customer_ids: Sequence[str], fields: Sequence[str] | None = None
    ) -> list[CustomerRecord]:
        """Mirror the provider: all cycle rows, input order then cycle."""
        unique_ids = dedupe(customer_ids)
        rows_by_customer: dict[str, list[CustomerRecord]] = {}
        for record in self._customers:
            if record.CustomerID in unique_ids:
                rows_by_customer.setdefault(record.CustomerID, []).append(record)
        ordered: list[CustomerRecord] = []
        for customer_id in unique_ids:
            for record in sorted(
                rows_by_customer.get(customer_id, []),
                key=lambda row: row.BillingCycleStart or datetime.max.date(),
            ):
                ordered.append(_projection(record, fields))
        return ordered

    async def search_customers(
        self,
        filters: CustomerFilters,
        fields: Sequence[str] | None = None,
        limit: int | None = None,
    ) -> list[CustomerRecord]:
        """Mirror the provider: whitelisted filters, CustomerID order."""
        matches = [record for record in self._customers if self._matches(record, filters)]
        matches.sort(
            key=lambda row: (row.CustomerID or "", row.BillingCycleStart or datetime.max.date())
        )
        if limit is not None:
            matches = matches[:limit]
        return [_projection(record, fields) for record in matches]

    def _matches(self, record: CustomerRecord, filters: CustomerFilters) -> bool:
        if filters.customer_ids is not None and record.CustomerID not in set(filters.customer_ids):
            return False
        if filters.region is not None and record.region != filters.region:
            return False
        if filters.plan_type is not None and record.plan_type != filters.plan_type:
            return False
        if filters.churn_label is not None:
            latest = self._latest_customer_row(record.CustomerID or "")
            if latest is None or latest.Churn != filters.churn_label:
                return False
        return True

    async def fetch_transactions(
        self, transaction_ids: Sequence[int], fields: Sequence[str] | None = None
    ) -> list[TransactionRecord]:
        """Mirror the provider: by id, input order."""
        unique_ids = list(dict.fromkeys(transaction_ids))
        rows_by_id = {row.id: row for row in self._transactions if row.id is not None}
        return [
            _projection(rows_by_id[transaction_id], fields)
            for transaction_id in unique_ids
            if transaction_id in rows_by_id
        ]

    async def fetch_transactions_by_customer(
        self, customer_ids: Sequence[str], fields: Sequence[str] | None = None
    ) -> list[TransactionRecord]:
        """Mirror the provider: by customer, then id."""
        unique_ids = dedupe(customer_ids)
        ordered: list[TransactionRecord] = []
        for customer_id in unique_ids:
            for row in self._transactions:
                if row.customer_id == customer_id:
                    ordered.append(_projection(row, fields))
        return ordered

    async def fetch_churn_features(self, customer_ids: Sequence[str]) -> list[ChurnFeaturesRecord]:
        """Mirror the provider: latest cycle per customer."""
        unique_ids = dedupe(customer_ids)
        features: list[ChurnFeaturesRecord] = []
        for customer_id in unique_ids:
            latest = self._latest_customer_row(customer_id)
            if latest is None:
                continue
            features.append(
                ChurnFeaturesRecord(
                    CustomerID=latest.CustomerID or "",
                    BillingCycleStart=latest.BillingCycleStart or datetime.max.date(),
                    PaymentStatus=latest.PaymentStatus or "",
                    PrimaryIssueType=latest.PrimaryIssueType or "",
                    SupportChannel=latest.SupportChannel or "",
                    TotalBillAmount=latest.TotalBillAmount or 0.0,
                    CallMinutes=latest.CallMinutes or 0.0,
                    DataUsageGB=latest.DataUsageGB or 0.0,
                    SMSCount=latest.SMSCount or 0.0,
                    InternetSessions=latest.InternetSessions or 0.0,
                    LateFee=latest.LateFee or 0.0,
                    DiscountsApplied=latest.DiscountsApplied or 0.0,
                    SupportInteractionCount=latest.SupportInteractionCount or 0.0,
                    ResolutionTimeMinutes=latest.ResolutionTimeMinutes or 0.0,
                    SatisfactionScore=latest.SatisfactionScore or 0.0,
                    EscalationFlag=latest.EscalationFlag or 0.0,
                )
            )
        return features

    async def fetch_customer_locations(
        self, customer_ids: Sequence[str]
    ) -> list[CustomerLocationRecord]:
        """Mirror the provider: first row's per-customer constants."""
        unique_ids = dedupe(customer_ids)
        locations: list[CustomerLocationRecord] = []
        for customer_id in unique_ids:
            first = next((row for row in self._customers if row.CustomerID == customer_id), None)
            if first is None:
                continue
            locations.append(
                CustomerLocationRecord(
                    CustomerID=first.CustomerID or "",
                    latitude=first.latitude or 0.0,
                    longitude=first.longitude or 0.0,
                    season=first.season or "",
                    weather=first.weather or "",
                    region=first.region or "",
                )
            )
        return locations

    # -- dashboard metrics ------------------------------------------------------

    async def get_metrics_summary(self) -> MetricsSummary:
        """Mirror the provider's metric definitions, in memory."""
        generated_at = datetime.now(UTC)
        run_id = self._latest_completed_run_id()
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
        run_predictions = [write for key, write in self._predictions.items() if key[0] == run_id]
        scored = {write.customer_id for write in run_predictions if write.model in ("churn", "qoe")}
        churn_rows = [write for write in run_predictions if write.model == "churn"]
        churn_positive = [write for write in churn_rows if write.label == "Will Churn"]
        fraud_rows = [write for write in run_predictions if write.model == "fraud"]
        fraud_positive = [write for write in fraud_rows if write.label == "Fraud"]
        qoe_rows = [write for write in run_predictions if write.model == "qoe"]

        regions: dict[str, list[float]] = {}
        for write in qoe_rows:
            region = self._customer_region(write.customer_id)
            if region is not None:
                regions.setdefault(region, []).append(write.score)
        region_qoes = [
            RegionQoe(
                region=region,
                avg_qoe=sum(scores) / len(scores),
                customers_scored=len(scores),
            )
            for region, scores in sorted(regions.items())
        ]
        worst_region = (
            min(region_qoes, key=lambda entry: (entry.avg_qoe, entry.region)).region
            if region_qoes
            else None
        )
        dollar = self._dollar_weights()
        revenue_at_risk = sum(
            dollar[write.customer_id] for write in churn_positive if write.customer_id in dollar
        )
        total_revenue_scored = sum(
            dollar[customer_id] for customer_id in scored if customer_id in dollar
        )
        return MetricsSummary(
            run_id=run_id,
            generated_at=generated_at,
            customers_scored=len(scored),
            transactions_scored=len(fraud_rows),
            overall_churn_rate=(len(churn_positive) / len(churn_rows) if churn_rows else None),
            fraud_count=len(fraud_positive),
            avg_qoe_by_region=region_qoes,
            worst_region=worst_region,
            revenue_at_risk=revenue_at_risk,
            total_revenue_scored=total_revenue_scored,
        )

    def _latest_completed_run_id(self) -> UUID | None:
        completed = [
            record for record in self._scoring_runs.values() if record.status == "completed"
        ]
        if not completed:
            return None
        latest = max(completed, key=lambda record: (record.created_at, record.run_id))
        return latest.run_id

    def _latest_customer_row(self, customer_id: str) -> CustomerRecord | None:
        rows = [row for row in self._customers if row.CustomerID == customer_id]
        if not rows:
            return None
        return max(rows, key=lambda row: (row.BillingCycleStart or datetime.min.date(),))

    def _customer_region(self, customer_id: str) -> str | None:
        latest = self._latest_customer_row(customer_id)
        return None if latest is None else latest.region

    def _dollar_weights(self) -> dict[str, float]:
        weights: dict[str, float] = {}
        for row in self._customers:
            if row.CustomerID is not None:
                weights.setdefault(row.CustomerID, row.dollar_weight or 0.0)
        return weights

    # -- scoring persistence -----------------------------------------------------

    async def create_scoring_run(self) -> ScoringRunRecord:
        """Mirror the provider: pending run, zero counters."""
        now = datetime.now(UTC)
        record = ScoringRunRecord(
            run_id=uuid.uuid4(),
            status="pending",
            created_at=now,
            started_at=None,
            finished_at=None,
            total_customers=0,
            processed_customers=0,
            failed_customers=0,
            error=None,
        )
        self._scoring_runs[record.run_id] = record
        return record.model_copy()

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
        """Mirror the provider: partial update, None means unchanged."""
        record = self._scoring_runs.get(run_id)
        if record is None:
            raise NotFoundError(f"no scoring run with id {run_id}")
        updates: dict[str, object] = {}
        if status is not None:
            updates["status"] = status
        if total_customers is not None:
            updates["total_customers"] = total_customers
        if processed_customers is not None:
            updates["processed_customers"] = processed_customers
        if failed_customers is not None:
            updates["failed_customers"] = failed_customers
        if error is not None:
            updates["error"] = error
        if finished:
            updates["finished_at"] = datetime.now(UTC)
        updated = record.model_copy(update=updates)
        self._scoring_runs[run_id] = updated
        return updated.model_copy()

    async def get_scoring_run(self, run_id: UUID) -> ScoringRunRecord | None:
        """Mirror the provider: the run, or None when unknown."""
        record = self._scoring_runs.get(run_id)
        return None if record is None else record.model_copy()

    async def list_scoring_runs(self) -> list[ScoringRunRecord]:
        """Mirror the provider: most recent first."""
        records = sorted(
            self._scoring_runs.values(),
            key=lambda record: (record.created_at, record.run_id),
            reverse=True,
        )
        return [record.model_copy() for record in records]

    async def record_predictions(self, run_id: UUID, predictions: Sequence[PredictionWrite]) -> int:
        """Mirror the provider: upsert per natural key."""
        if run_id not in self._scoring_runs:
            raise NotFoundError(f"no scoring run with id {run_id}")
        for prediction in predictions:
            key: PredictionKey = (
                run_id,
                prediction.model,
                prediction.customer_id,
                prediction.transaction_id,
            )
            self._predictions[key] = prediction.model_copy()
        return len(predictions)

    # -- chat persistence ----------------------------------------------------------

    async def create_chat_session(self) -> ChatSessionRecord:
        """Mirror the provider: empty session."""
        now = datetime.now(UTC)
        record = ChatSessionRecord(
            session_id=uuid.uuid4(),
            title=None,
            created_at=now,
            updated_at=now,
        )
        self._chat_sessions[record.session_id] = record
        self._chat_messages[record.session_id] = []
        return record.model_copy()

    async def get_chat_session(self, session_id: UUID) -> ChatSessionRecord | None:
        """Mirror the provider: the session, or None when unknown."""
        record = self._chat_sessions.get(session_id)
        return None if record is None else record.model_copy()

    async def list_chat_sessions(self) -> list[ChatSessionRecord]:
        """Mirror the provider: most recent first."""
        records = sorted(
            self._chat_sessions.values(),
            key=lambda record: (record.created_at, record.session_id),
            reverse=True,
        )
        return [record.model_copy() for record in records]

    async def append_chat_messages(
        self, session_id: UUID, messages: Sequence[ChatMessageWrite]
    ) -> list[ChatMessageRecord]:
        """Mirror the provider: 1-based monotonic positions."""
        chat_session = self._chat_sessions.get(session_id)
        if chat_session is None:
            raise NotFoundError(f"no chat session with id {session_id}")
        existing = self._chat_messages.setdefault(session_id, [])
        next_position = len(existing) + 1
        now = datetime.now(UTC)
        records = [
            ChatMessageRecord(
                message_id=uuid.uuid4(),
                session_id=session_id,
                position=next_position + offset,
                role=message.role,
                content=message.content,
                tool_name=message.tool_name,
                created_at=now,
            )
            for offset, message in enumerate(messages)
        ]
        existing.extend(records)
        self._chat_sessions[session_id] = chat_session.model_copy(update={"updated_at": now})
        return [record.model_copy() for record in records]

    async def list_chat_messages(self, session_id: UUID) -> list[ChatMessageRecord]:
        """Mirror the provider: append order; [] when unknown."""
        records = self._chat_messages.get(session_id, [])
        return [record.model_copy() for record in records]
