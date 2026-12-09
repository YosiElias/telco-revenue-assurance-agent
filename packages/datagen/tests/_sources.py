"""Shared fixtures for the datagen suite.

No ``conftest.py`` here on purpose: test-module basenames must stay globally
unique under the workspace's single mypy run, and ``packages/data`` already
owns ``conftest`` while ``packages/api`` owns ``_support``. Test files import
this module explicitly (the sibling-import pattern both suites use).

The frames are reduced-scale synthetic carriers of the REAL HuggingFace
datasets' column names and shapes: churn (``CustomerID`` + billing-cycle rows
including ``TotalBillAmount`` / ``BillingCycleStart`` / ``HasChurned`` and the
preprocessing-consumed columns), RAFM (the 13-feature transaction columns
including ``Plan_Type`` / ``Fraud``), Starlink (``latitude`` / ``longitude``
plus ``season`` / ``weather``). The fixture generator has its own fixed seed,
independent of ``DATAGEN_SEED``, so fixtures never drift between test runs.

``ENCODER_SEASON_CLASSES`` / ``ENCODER_WEATHER_CLASSES`` are the QoE label
encoders' training vocabulary — the distinct season/weather values of the
Telco-AIX starlink training CSV (``data/starlink_data.csv`` at the pinned
ref, which is the ``fenar/starlink`` dataset the generator downloads). The
geo tests assert every generated value stays inside this vocabulary.

Nothing here touches the network: these frames stand in for the HuggingFace
download through the injectable loader seam in ``datagen.sources``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import sqlalchemy as sa

from data import DatabaseSettings
from data.models import Base
from datagen.settings import DatagenSettings
from datagen.sources import DatasetLoader, SourceFrames

#: The QoE label encoders' ``classes_`` for season (training vocabulary).
ENCODER_SEASON_CLASSES: tuple[str, ...] = ("Fall", "Spring", "Summer", "Winter")

#: The QoE label encoders' ``classes_`` for weather (training vocabulary).
ENCODER_WEATHER_CLASSES: tuple[str, ...] = (
    "Clear",
    "Dense_Fog",
    "Heavy_Rain",
    "Light_Rain",
    "Moderate_Rain",
    "Rain",
    "Snow",
)

#: Roughly the real Starlink per-class mean QoE scores, so the fixture's
#: worst class (lowest mean) is Heavy_Rain exactly as in the source data.
_WEATHER_BASE_QOE: dict[str, float] = {
    "Clear": 89.9,
    "Light_Rain": 83.7,
    "Dense_Fog": 78.7,
    "Rain": 74.2,
    "Moderate_Rain": 72.2,
    "Snow": 64.9,
    "Heavy_Rain": 58.9,
}

#: Fixed seed for fixture data (independent of the generator's DATAGEN_SEED).
FIXTURE_SEED = 20260101

_CHURN_COLUMNS: tuple[str, ...] = (
    "CustomerID",
    "BillingCycleStart",
    "BillingCycleEnd",
    "CallMinutes",
    "DataUsageGB",
    "SMSCount",
    "InternetSessions",
    "TotalBillAmount",
    "PaymentStatus",
    "PaymentDueDate",
    "LateFee",
    "DiscountsApplied",
    "SupportInteractionCount",
    "LastInteractionDate",
    "PrimaryIssueType",
    "ResolutionTimeMinutes",
    "SatisfactionScore",
    "EscalationFlag",
    "SupportChannel",
    "HasChurned",
)

_RAFM_COLUMNS: tuple[str, ...] = (
    "Call_Duration",
    "Data_Usage",
    "Sms_Count",
    "Roaming_Indicator",
    "MobileWallet_Use",
    "Plan_Type",
    "Cost",
    "Cellular_Location_Distance",
    "Personal_Pin_Used",
    "Avg_Call_Duration",
    "Avg_Data_Usage",
    "Avg_Cost",
    "Fraud",
)


def make_settings(**overrides: int | float | str) -> DatagenSettings:
    """Environment-free generator settings (defaults from the work unit)."""
    values: dict[str, Any] = {}
    values.update(overrides)
    return DatagenSettings(**values)


def make_db_settings(**overrides: str | int) -> DatabaseSettings:
    """Environment-free database settings for the injected-engine paths."""
    values: dict[str, Any] = {
        "POSTGRES_HOST": "store.test",
        "POSTGRES_PORT": "5432",
        "POSTGRES_DB": "store",
        "POSTGRES_USER": "datagen",
        "POSTGRES_PASSWORD": "",
    }
    values.update(overrides)
    return DatabaseSettings(**values)


def churn_frame(n_customers: int = 48, *, fixture_seed: int = FIXTURE_SEED) -> pd.DataFrame:
    """Reduced-scale churn source: billing-cycle rows, ~half churned on the latest cycle.

    Every customer's last cycle carries ``HasChurned`` exactly when the
    customer index is even (a ~50/50 latest-cycle split the coupling tests
    measure); customers whose index is divisible by 7 also churn on their
    second-to-last cycle, so the latest-cycle rule is exercised against
    mid-history churn. A few rows carry empty ``PaymentStatus`` /
    ``PrimaryIssueType`` / ``TotalBillAmount`` values for the
    empirical-probability fill tests.
    """
    rng = np.random.default_rng(fixture_seed)
    rows: list[dict[str, object]] = []
    for index in range(n_customers):
        customer_id = f"CUST-{index:04d}"
        cycles = 1 + int(index % 3)
        for cycle in range(cycles):
            start = pd.Timestamp("2020-01-01") + pd.DateOffset(months=cycle)
            end = start + pd.DateOffset(months=1) - pd.DateOffset(days=1)
            last = cycle == cycles - 1
            churned = last and index % 2 == 0
            if not churned and index % 7 == 0 and cycle == cycles - 2:
                churned = True
            rows.append(
                {
                    "CustomerID": customer_id,
                    "BillingCycleStart": start.strftime("%Y-%m-%d"),
                    "BillingCycleEnd": end.strftime("%Y-%m-%d"),
                    "CallMinutes": int(rng.integers(100, 500)),
                    "DataUsageGB": round(float(rng.uniform(10, 90)), 2),
                    "SMSCount": int(rng.integers(50, 200)),
                    "InternetSessions": int(rng.integers(1, 15)),
                    "TotalBillAmount": round(float(rng.uniform(20, 120)), 2),
                    "PaymentStatus": ["Paid", "Partial", "Unpaid"][int(rng.integers(0, 3))],
                    "PaymentDueDate": (end + pd.DateOffset(days=5)).strftime("%Y-%m-%d"),
                    "LateFee": 0.0 if bool(rng.integers(0, 2)) else 4.5,
                    "DiscountsApplied": round(float(rng.uniform(0, 20)), 2),
                    "SupportInteractionCount": int(rng.integers(0, 6)),
                    "LastInteractionDate": (start + pd.DateOffset(days=10)).strftime("%Y-%m-%d"),
                    "PrimaryIssueType": ["Technical", "Billing", "Service Quality"][
                        int(rng.integers(0, 3))
                    ],
                    "ResolutionTimeMinutes": int(rng.integers(20, 120)),
                    "SatisfactionScore": int(rng.integers(1, 6)),
                    "EscalationFlag": bool(rng.integers(0, 5) == 0),
                    "SupportChannel": ["Phone", "Chat", "Email"][int(rng.integers(0, 3))],
                    "HasChurned": bool(churned),
                }
            )
    frame = pd.DataFrame(rows, columns=list(_CHURN_COLUMNS))
    # Sparse empties for the fill tests (deterministic positions).
    frame.loc[frame.index[3::13], "PaymentStatus"] = ""
    frame.loc[frame.index[5::17], "PrimaryIssueType"] = ""
    frame.loc[frame.index[7::19], "TotalBillAmount"] = np.nan
    return frame


def rafm_frame(n_rows: int = 960, *, fixture_seed: int = FIXTURE_SEED) -> pd.DataFrame:
    """Reduced-scale RAFM source: the 13 transaction features plus the label."""
    rng = np.random.default_rng(fixture_seed + 1)
    plans = np.array(["prepaid", "postpaid"], dtype=object)
    frame = pd.DataFrame(
        {
            "Call_Duration": rng.uniform(1, 60, n_rows).round(3),
            "Data_Usage": rng.uniform(50, 500, n_rows).round(3),
            "Sms_Count": rng.integers(1, 20, n_rows),
            "Roaming_Indicator": rng.integers(0, 2, n_rows),
            "MobileWallet_Use": rng.integers(0, 2, n_rows),
            "Plan_Type": rng.choice(plans, size=n_rows),
            "Cost": rng.uniform(5, 80, n_rows).round(3),
            "Cellular_Location_Distance": rng.uniform(1, 10, n_rows).round(3),
            "Personal_Pin_Used": rng.integers(0, 2, n_rows),
            "Avg_Call_Duration": rng.uniform(1, 40, n_rows).round(3),
            "Avg_Data_Usage": rng.uniform(50, 400, n_rows).round(3),
            "Avg_Cost": rng.uniform(0, 90, n_rows).round(3),
            "Fraud": (rng.uniform(size=n_rows) < 0.05).astype(int),
        },
        columns=list(_RAFM_COLUMNS),
    )
    frame.loc[frame.index[9::23], "Plan_Type"] = ""
    return frame


def starlink_frame(n_rows: int = 360, *, fixture_seed: int = FIXTURE_SEED) -> pd.DataFrame:
    """Reduced-scale Starlink source: coordinates, classes and QoE scores."""
    rng = np.random.default_rng(fixture_seed + 2)
    weathers = np.array(sorted(_WEATHER_BASE_QOE), dtype=object)
    seasons = np.array(ENCODER_SEASON_CLASSES, dtype=object)
    weather = rng.choice(weathers, size=n_rows)
    base_qoe = np.array([_WEATHER_BASE_QOE[str(value)] for value in weather])
    return pd.DataFrame(
        {
            "latitude": rng.uniform(-50.0, 55.0, n_rows).round(5),
            "longitude": rng.uniform(-170.0, 160.0, n_rows).round(5),
            "season": rng.choice(seasons, size=n_rows),
            "weather": weather,
            "qoe_score": (base_qoe + rng.uniform(-1.5, 1.5, n_rows)).round(2),
        }
    )


def default_sources(**scale: int) -> SourceFrames:
    """The default reduced-scale source set (or a scaled variant)."""
    customers = scale.get("customers", 48)
    transactions = scale.get("transactions", 960)
    locations = scale.get("locations", 360)
    return SourceFrames(
        churn=churn_frame(customers),
        rafm=rafm_frame(transactions),
        starlink=starlink_frame(locations),
    )


def stub_loaders(sources: SourceFrames) -> dict[str, DatasetLoader]:
    """Loader stubs returning the given frames (the network seam)."""
    return {
        "churn": lambda _dataset_id: sources.churn,
        "rafm": lambda _dataset_id: sources.rafm,
        "starlink": lambda _dataset_id: sources.starlink,
    }


def store_engine(path: Path) -> sa.Engine:
    """A sqlite engine over the data package's models, stamped at head "002".

    The migration chain's tables plus an ``alembic_version`` row matching the
    expected head — the "ready" store the seed Job waits for.
    """
    engine = sa.create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            sa.text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)")
        )
        connection.execute(sa.text("DELETE FROM alembic_version"))
        connection.execute(sa.text("INSERT INTO alembic_version (version_num) VALUES ('002')"))
    return engine


def empty_engine(path: Path) -> sa.Engine:
    """A sqlite engine that accepts connections but exposes no tables."""
    return sa.create_engine(f"sqlite:///{path}")


#: Static count queries (no string-built SQL anywhere in the helpers).
_COUNT_QUERIES: dict[str, sa.TextClause] = {
    "customers": sa.text("SELECT COUNT(*) FROM customers"),
    "transactions": sa.text("SELECT COUNT(*) FROM transactions"),
    "seed_marker": sa.text("SELECT COUNT(*) FROM seed_marker"),
}


def table_counts(engine: sa.Engine) -> dict[str, int]:
    """Row counts of the store tables (aggregate comparison helper)."""
    counts: dict[str, int] = {}
    with engine.connect() as connection:
        for table, query in _COUNT_QUERIES.items():
            counts[table] = int(connection.execute(query).scalar_one())
    return counts


def store_aggregates(engine: sa.Engine) -> dict[str, float]:
    """Deterministic SQL aggregates over the seeded store (ac-7)."""
    with engine.connect() as connection:
        return {
            "customer_rows": float(
                connection.execute(sa.text("SELECT COUNT(*) FROM customers")).scalar_one()
            ),
            "transaction_rows": float(
                connection.execute(sa.text("SELECT COUNT(*) FROM transactions")).scalar_one()
            ),
            "distinct_customers": float(
                connection.execute(
                    sa.text('SELECT COUNT(DISTINCT "CustomerID") FROM customers')
                ).scalar_one()
            ),
            "total_bills": float(
                connection.execute(
                    sa.text('SELECT SUM("TotalBillAmount") FROM customers')
                ).scalar_one()
            ),
            "dollar_weights": float(
                connection.execute(sa.text("SELECT SUM(dollar_weight) FROM customers")).scalar_one()
            ),
            "fraud_sum": float(
                connection.execute(sa.text('SELECT SUM("Fraud") FROM transactions')).scalar_one()
            ),
        }
