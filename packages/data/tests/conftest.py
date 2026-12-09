"""Shared fixtures: a scratch sqlite database, seeded data, query counting.

The schema is plain relational, so the suites run against a file-backed
sqlite database (``aiosqlite`` for the async service paths, the stdlib sync
driver for Alembic) — no live PostgreSQL, no skips. A file (not :memory:)
is deliberate: the restart test re-opens the same database through a fresh
engine and session factory.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from types import TracebackType
from typing import TypedDict

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from data.models import Base, Customer, Transaction
from data.records import CustomerRecord, TransactionRecord
from data.service import SqlAlchemyDataService

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"


# -- fixture data (single source of truth for ORM seeding and the fake) --------


@dataclass(frozen=True)
class CustomerSpec:
    """One billing-cycle row; per-customer attributes stay constant."""

    CustomerID: str
    BillingCycleStart: date
    PaymentStatus: str
    PrimaryIssueType: str
    SupportChannel: str
    TotalBillAmount: float
    Churn: int
    latitude: float
    longitude: float
    region: str
    season: str
    weather: str
    plan_type: str
    dollar_weight: float
    # The churn model's remaining features (schema revision 002): neutral
    # defaults, overridden per spec where a test cares.
    CallMinutes: float = 200.0
    DataUsageGB: float = 30.0
    SMSCount: float = 100.0
    InternetSessions: float = 5.0
    LateFee: float = 0.0
    DiscountsApplied: float = 0.0
    SupportInteractionCount: float = 1.0
    ResolutionTimeMinutes: float = 60.0
    SatisfactionScore: float = 3.0
    EscalationFlag: float = 0.0


@dataclass(frozen=True)
class TransactionSpec:
    customer_id: str
    Call_Duration: float
    Data_Usage: float
    Sms_Count: int
    Roaming_Indicator: int
    MobileWallet_Use: int
    Cost: float
    Personal_Pin_Used: int
    Cellular_Location_Distance: float
    Avg_Call_Duration: float
    Avg_Data_Usage: float
    Avg_Cost: float
    Plan_Type: str
    Fraud: int


class CustomerConstants(TypedDict):
    """Per-customer constants (constant per CustomerID by generator rule)."""

    latitude: float
    longitude: float
    region: str
    season: str
    weather: str
    plan_type: str
    dollar_weight: float


C_100 = CustomerConstants(
    latitude=1.0,
    longitude=2.0,
    region="region-01",
    season="Winter",
    weather="Clear",
    plan_type="Postpaid",
    dollar_weight=100.0,
)
C_200 = CustomerConstants(
    latitude=3.0,
    longitude=4.0,
    region="region-01",
    season="Winter",
    weather="Rain",
    plan_type="Postpaid",
    dollar_weight=80.0,
)
C_300 = CustomerConstants(
    latitude=5.0,
    longitude=6.0,
    region="region-02",
    season="Spring",
    weather="Clear",
    plan_type="Prepaid",
    dollar_weight=60.0,
)
C_400 = CustomerConstants(
    latitude=7.0,
    longitude=8.0,
    region="region-02",
    season="Spring",
    weather="Cloudy",
    plan_type="Postpaid",
    dollar_weight=40.0,
)
C_500 = CustomerConstants(
    latitude=9.0,
    longitude=10.0,
    region="region-03",
    season="Winter",
    weather="Snow",
    plan_type="Prepaid",
    dollar_weight=25.0,
)

# Insertion order defines the surrogate ids (and the latest-cycle tie-break:
# C-500's two identical BillingCycleStart rows resolve to the first inserted).
CUSTOMER_SPECS: tuple[CustomerSpec, ...] = (
    CustomerSpec(
        CustomerID="C-100",
        BillingCycleStart=date(2026, 1, 5),
        PaymentStatus="Paid",
        PrimaryIssueType="",
        SupportChannel="Phone",
        TotalBillAmount=100.0,
        Churn=0,
        **C_100,
    ),
    CustomerSpec(
        CustomerID="C-100",
        BillingCycleStart=date(2026, 2, 5),
        PaymentStatus="Unpaid",
        PrimaryIssueType="Billing",
        SupportChannel="Chat",
        TotalBillAmount=120.0,
        Churn=1,
        **C_100,
    ),
    CustomerSpec(
        CustomerID="C-200",
        BillingCycleStart=date(2026, 1, 5),
        PaymentStatus="Paid",
        PrimaryIssueType="",
        SupportChannel="Email",
        TotalBillAmount=80.0,
        Churn=1,
        **C_200,
    ),
    CustomerSpec(
        CustomerID="C-200",
        BillingCycleStart=date(2026, 2, 5),
        PaymentStatus="Unpaid",
        PrimaryIssueType="",
        SupportChannel="Email",
        TotalBillAmount=90.0,
        Churn=0,
        **C_200,
    ),
    CustomerSpec(
        CustomerID="C-300",
        BillingCycleStart=date(2026, 1, 5),
        PaymentStatus="Paid",
        PrimaryIssueType="Technical",
        SupportChannel="Phone",
        TotalBillAmount=60.0,
        Churn=0,
        **C_300,
    ),
    CustomerSpec(
        CustomerID="C-400",
        BillingCycleStart=date(2026, 3, 5),
        PaymentStatus="Partial",
        PrimaryIssueType="Service Quality",
        SupportChannel="Chat",
        TotalBillAmount=40.0,
        Churn=1,
        **C_400,
    ),
    CustomerSpec(
        CustomerID="C-500",
        BillingCycleStart=date(2026, 2, 5),
        PaymentStatus="Paid",
        PrimaryIssueType="",
        SupportChannel="Phone",
        TotalBillAmount=10.0,
        Churn=0,
        **C_500,
    ),
    CustomerSpec(
        CustomerID="C-500",
        BillingCycleStart=date(2026, 2, 5),
        PaymentStatus="Unpaid",
        PrimaryIssueType="",
        SupportChannel="Phone",
        TotalBillAmount=20.0,
        Churn=0,
        **C_500,
    ),
)

TRANSACTION_SPECS: tuple[TransactionSpec, ...] = (
    TransactionSpec(
        customer_id="C-100",
        Call_Duration=10.5,
        Data_Usage=1.5,
        Sms_Count=5,
        Roaming_Indicator=0,
        MobileWallet_Use=1,
        Cost=20.0,
        Personal_Pin_Used=0,
        Cellular_Location_Distance=3.2,
        Avg_Call_Duration=9.5,
        Avg_Data_Usage=1.4,
        Avg_Cost=19.0,
        Plan_Type="Postpaid",
        Fraud=0,
    ),
    TransactionSpec(
        customer_id="C-100",
        Call_Duration=99.9,
        Data_Usage=8.8,
        Sms_Count=42,
        Roaming_Indicator=1,
        MobileWallet_Use=0,
        Cost=88.0,
        Personal_Pin_Used=3,
        Cellular_Location_Distance=51.7,
        Avg_Call_Duration=11.0,
        Avg_Data_Usage=1.6,
        Avg_Cost=21.0,
        Plan_Type="Postpaid",
        Fraud=1,
    ),
    TransactionSpec(
        customer_id="C-200",
        Call_Duration=5.0,
        Data_Usage=0.5,
        Sms_Count=2,
        Roaming_Indicator=0,
        MobileWallet_Use=0,
        Cost=7.5,
        Personal_Pin_Used=0,
        Cellular_Location_Distance=1.1,
        Avg_Call_Duration=5.2,
        Avg_Data_Usage=0.6,
        Avg_Cost=7.4,
        Plan_Type="Postpaid",
        Fraud=0,
    ),
    TransactionSpec(
        customer_id="C-300",
        Call_Duration=60.0,
        Data_Usage=4.0,
        Sms_Count=30,
        Roaming_Indicator=1,
        MobileWallet_Use=1,
        Cost=45.0,
        Personal_Pin_Used=2,
        Cellular_Location_Distance=12.3,
        Avg_Call_Duration=20.0,
        Avg_Data_Usage=2.0,
        Avg_Cost=15.0,
        Plan_Type="Prepaid",
        Fraud=1,
    ),
)


def _derived_dates(cycle_start: date) -> tuple[date, date, date]:
    """Deterministic BillingCycleEnd / PaymentDueDate / LastInteractionDate."""
    return (
        cycle_start + timedelta(days=27),
        cycle_start + timedelta(days=30),
        cycle_start + timedelta(days=20),
    )


def _churn_feature_fields(spec: CustomerSpec) -> dict[str, float]:
    """The churn model's feature fields, shared by the ORM and record builders."""
    return {
        "CallMinutes": spec.CallMinutes,
        "DataUsageGB": spec.DataUsageGB,
        "SMSCount": spec.SMSCount,
        "InternetSessions": spec.InternetSessions,
        "LateFee": spec.LateFee,
        "DiscountsApplied": spec.DiscountsApplied,
        "SupportInteractionCount": spec.SupportInteractionCount,
        "ResolutionTimeMinutes": spec.ResolutionTimeMinutes,
        "SatisfactionScore": spec.SatisfactionScore,
        "EscalationFlag": spec.EscalationFlag,
    }


def make_customer(spec: CustomerSpec) -> Customer:
    cycle_end, due, interaction = _derived_dates(spec.BillingCycleStart)
    return Customer(
        CustomerID=spec.CustomerID,
        BillingCycleStart=spec.BillingCycleStart,
        BillingCycleEnd=cycle_end,
        PaymentDueDate=due,
        LastInteractionDate=interaction,
        PaymentStatus=spec.PaymentStatus,
        PrimaryIssueType=spec.PrimaryIssueType,
        SupportChannel=spec.SupportChannel,
        TotalBillAmount=spec.TotalBillAmount,
        Churn=spec.Churn,
        latitude=spec.latitude,
        longitude=spec.longitude,
        region=spec.region,
        season=spec.season,
        weather=spec.weather,
        plan_type=spec.plan_type,
        dollar_weight=spec.dollar_weight,
        **_churn_feature_fields(spec),
    )


def customer_record(spec: CustomerSpec) -> CustomerRecord:
    cycle_end, due, interaction = _derived_dates(spec.BillingCycleStart)
    return CustomerRecord(
        CustomerID=spec.CustomerID,
        BillingCycleStart=spec.BillingCycleStart,
        BillingCycleEnd=cycle_end,
        PaymentDueDate=due,
        LastInteractionDate=interaction,
        PaymentStatus=spec.PaymentStatus,
        PrimaryIssueType=spec.PrimaryIssueType,
        SupportChannel=spec.SupportChannel,
        TotalBillAmount=spec.TotalBillAmount,
        Churn=spec.Churn,
        latitude=spec.latitude,
        longitude=spec.longitude,
        region=spec.region,
        season=spec.season,
        weather=spec.weather,
        plan_type=spec.plan_type,
        dollar_weight=spec.dollar_weight,
        **_churn_feature_fields(spec),
    )


def transaction_record(spec: TransactionSpec, transaction_id: int) -> TransactionRecord:
    return TransactionRecord(
        id=transaction_id,
        customer_id=spec.customer_id,
        Call_Duration=spec.Call_Duration,
        Data_Usage=spec.Data_Usage,
        Sms_Count=spec.Sms_Count,
        Roaming_Indicator=spec.Roaming_Indicator,
        MobileWallet_Use=spec.MobileWallet_Use,
        Cost=spec.Cost,
        Personal_Pin_Used=spec.Personal_Pin_Used,
        Cellular_Location_Distance=spec.Cellular_Location_Distance,
        Avg_Call_Duration=spec.Avg_Call_Duration,
        Avg_Data_Usage=spec.Avg_Data_Usage,
        Avg_Cost=spec.Avg_Cost,
        Plan_Type=spec.Plan_Type,
        Fraud=spec.Fraud,
    )


def make_transaction(spec: TransactionSpec) -> Transaction:
    record = transaction_record(spec, transaction_id=0)
    return Transaction(
        customer_id=record.customer_id,
        Call_Duration=record.Call_Duration,
        Data_Usage=record.Data_Usage,
        Sms_Count=record.Sms_Count,
        Roaming_Indicator=record.Roaming_Indicator,
        MobileWallet_Use=record.MobileWallet_Use,
        Cost=record.Cost,
        Personal_Pin_Used=record.Personal_Pin_Used,
        Cellular_Location_Distance=record.Cellular_Location_Distance,
        Avg_Call_Duration=record.Avg_Call_Duration,
        Avg_Data_Usage=record.Avg_Data_Usage,
        Avg_Cost=record.Avg_Cost,
        Plan_Type=record.Plan_Type,
        Fraud=record.Fraud,
    )


def make_single_cycle_customer(customer_id: str, cycle: date) -> Customer:
    """A generic one-cycle customer (volume tests: chunking, batching)."""
    spec = CustomerSpec(
        CustomerID=customer_id,
        BillingCycleStart=cycle,
        PaymentStatus="Paid",
        PrimaryIssueType="",
        SupportChannel="Phone",
        TotalBillAmount=10.0,
        Churn=0,
        latitude=1.0,
        longitude=2.0,
        region="region-01",
        season="Winter",
        weather="Clear",
        plan_type="Postpaid",
        dollar_weight=10.0,
    )
    return make_customer(spec)


# -- fixtures -------------------------------------------------------------------


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "app.db"


@pytest.fixture
async def engine(db_path: Path) -> AsyncIterator[AsyncEngine]:
    """A file-backed sqlite engine with the schema created from the models."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
def session_factory(
    engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """The worker-mode session factory (two session modes, one factory)."""
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


@pytest.fixture
async def session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """An injected session; the test (like the caller) owns the transaction."""
    async with session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture
def service(session: AsyncSession, engine: AsyncEngine) -> SqlAlchemyDataService:
    """Service over the injected session; small chunk size exercises batching."""
    return SqlAlchemyDataService(session, engine=engine, chunk_size=3)


@pytest.fixture
async def seeded(session: AsyncSession) -> None:
    """The fixture dataset, committed (ids follow insertion order)."""
    session.add_all(make_customer(spec) for spec in CUSTOMER_SPECS)
    session.add_all(make_transaction(spec) for spec in TRANSACTION_SPECS)
    await session.commit()


@pytest.fixture
def customer_records() -> list[CustomerRecord]:
    """The same dataset as records, for seeding the in-memory fake."""
    return [customer_record(spec) for spec in CUSTOMER_SPECS]


@pytest.fixture
def transaction_records() -> list[TransactionRecord]:
    """Transaction records with the ids the identity column assigns."""
    return [
        transaction_record(spec, transaction_id=index + 1)
        for index, spec in enumerate(TRANSACTION_SPECS)
    ]


@pytest.fixture
def run_migrations() -> Callable[[Path], None]:
    """Run this package's Alembic chain against a scratch sqlite database."""

    def _run(db_path: Path) -> None:
        config = Config()
        config.set_main_option("script_location", str(ALEMBIC_DIR))
        config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        command.upgrade(config, "head")

    return _run


class QueryCounter:
    """Counts statements (and SELECTs) executed through an engine."""

    def __init__(self) -> None:
        self.statements = 0
        self.selects = 0

    def before_cursor_execute(
        self,
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        self.statements += 1
        if statement.lstrip().upper().startswith("SELECT"):
            self.selects += 1


@pytest.fixture
def query_counter(engine: AsyncEngine) -> Iterator[QueryCounter]:
    counter = QueryCounter()
    event.listen(engine.sync_engine, "before_cursor_execute", counter.before_cursor_execute)
    yield counter
    event.remove(engine.sync_engine, "before_cursor_execute", counter.before_cursor_execute)


class BlackHoleEngine:
    """An engine stand-in whose connections never answer (AC-8 stub)."""

    def begin(self) -> BlackHoleContext:
        return BlackHoleContext()


class BlackHoleContext:
    async def __aenter__(self) -> BlackHoleConnection:
        await asyncio.sleep(3600)
        raise AssertionError("unreachable")

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None


class BlackHoleConnection:
    async def execute(self, statement: object) -> object:
        await asyncio.sleep(3600)
        raise AssertionError("unreachable")
