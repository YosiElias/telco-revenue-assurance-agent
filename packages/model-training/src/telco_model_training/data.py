from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import numpy as np
from sklearn.model_selection import train_test_split

from telco_data_store.settings import DatasetSource
from telco_data_store.sources import RawSourceRow, SourceRecord, iter_source_rows

CHURN_FEATURE_NAMES = ("latest_total_bill_amount", "plan_type")
FRAUD_FEATURE_NAMES = (
    "plan_type",
    "call_duration",
    "data_usage",
    "sms_count",
    "roaming_indicator",
    "mobile_wallet_use",
    "cost",
    "cellular_location_distance",
    "personal_pin_used",
    "avg_call_duration",
    "avg_data_usage",
    "avg_cost",
)
QOE_FEATURE_NAMES = ("latitude", "longitude", "season", "weather")
PLAN_TYPE_ENCODING = {"prepaid": 0.0, "postpaid": 1.0}
SEASON_ENCODING = {"winter": 0.0, "spring": 1.0, "summer": 2.0, "autumn": 3.0, "fall": 3.0}
WEATHER_ENCODING = {"clear": 0.0, "cloudy": 1.0, "rain": 2.0, "snow": 3.0}


@dataclass(frozen=True)
class TrainingDataset:
    features: np.ndarray
    labels: np.ndarray
    feature_names: tuple[str, ...]
    source: DatasetSource
    row_count: int


@dataclass(frozen=True)
class SplitDataset:
    train_features: np.ndarray
    test_features: np.ndarray
    train_labels: np.ndarray
    test_labels: np.ndarray
    feature_names: tuple[str, ...]
    source: DatasetSource
    train_row_numbers: tuple[int, ...]
    test_row_numbers: tuple[int, ...]


def _boolean(value: str, field_name: str) -> float:
    normalized = value.strip().casefold()
    if normalized in {"true", "1", "yes"}:
        return 1.0
    if normalized in {"false", "0", "no"}:
        return 0.0
    raise ValueError(f"{field_name} must be a boolean, received {value!r}")


def _float(record: SourceRecord, field_name: str) -> float:
    value = record.get(field_name)
    if value is None:
        raise ValueError(f"required field {field_name} is missing")
    try:
        parsed = float(value)
    except ValueError as error:
        raise ValueError(f"{field_name} must be numeric") from error
    if not np.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite")
    return parsed


def _encoded_category(
    record: SourceRecord,
    field_name: str,
    encoding: dict[str, float],
) -> float:
    value = record.get(field_name)
    if value is None:
        raise ValueError(f"required field {field_name} is missing")
    encoded = encoding.get(value.strip().casefold())
    if encoded is None:
        raise ValueError(f"{field_name} has no supported category: {value!r}")
    return encoded


def _churn_label(record: SourceRecord) -> int:
    value = record.get("HasChurned")
    if value is None:
        raise ValueError("required field HasChurned is missing")
    return int(_boolean(value, "HasChurned"))


def _latest_churn_rows(rows: Sequence[RawSourceRow]) -> list[RawSourceRow]:
    latest: dict[str, tuple[datetime, int, RawSourceRow]] = {}
    for row in rows:
        record = SourceRecord(row)
        customer_id = record.get("CustomerID")
        cycle_start = record.get("BillingCycleStart")
        if not customer_id or not cycle_start:
            raise ValueError("churn rows require CustomerID and BillingCycleStart")
        try:
            parsed_start = datetime.fromisoformat(cycle_start.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError("BillingCycleStart must be an ISO-8601 timestamp") from error
        candidate = (parsed_start, row.row_number, row)
        current = latest.get(customer_id)
        if current is None or candidate[:2] > current[:2]:
            latest[customer_id] = candidate
    return [item[2] for item in latest.values()]


def load_churn_dataset(source: DatasetSource) -> TrainingDataset:
    rows = list(iter_source_rows(source))
    latest_rows = _latest_churn_rows(rows)
    if not latest_rows:
        raise ValueError("churn source is empty")
    features: list[list[float]] = []
    labels: list[int] = []
    for row in latest_rows:
        record = SourceRecord(row)
        features.append(
            [
                _float(record, "TotalBillAmount"),
                _encoded_category(record, "Plan_Type", PLAN_TYPE_ENCODING),
            ]
        )
        labels.append(_churn_label(record))
    return TrainingDataset(
        features=np.asarray(features, dtype=np.float32),
        labels=np.asarray(labels, dtype=np.int8),
        feature_names=CHURN_FEATURE_NAMES,
        source=source,
        row_count=len(latest_rows),
    )


def load_fraud_dataset(source: DatasetSource) -> TrainingDataset:
    features: list[list[float]] = []
    labels: list[int] = []
    for row in iter_source_rows(source):
        record = SourceRecord(row)
        row_features = [_encoded_category(record, "Plan_Type", PLAN_TYPE_ENCODING)]
        for field_name in FRAUD_FEATURE_NAMES[1:]:
            if field_name in {"roaming_indicator", "mobile_wallet_use", "personal_pin_used"}:
                value = record.get(_source_name(field_name))
                if value is None:
                    raise ValueError(f"required field {field_name} is missing")
                row_features.append(_boolean(value, field_name))
            else:
                row_features.append(_float(record, _source_name(field_name)))
        fraud = record.get("Fraud")
        if fraud is None:
            raise ValueError("required field Fraud is missing")
        features.append(row_features)
        labels.append(int(_boolean(fraud, "Fraud")))
    if not features:
        raise ValueError("fraud source is empty")
    return TrainingDataset(
        features=np.asarray(features, dtype=np.float32),
        labels=np.asarray(labels, dtype=np.int8),
        feature_names=FRAUD_FEATURE_NAMES,
        source=source,
        row_count=len(features),
    )


def _source_name(field_name: str) -> str:
    replacements = {
        "call_duration": "CallDuration",
        "data_usage": "DataUsage",
        "sms_count": "SMSCount",
        "roaming_indicator": "RoamingIndicator",
        "mobile_wallet_use": "MobileWalletUse",
        "cost": "Cost",
        "cellular_location_distance": "CellularLocationDistance",
        "personal_pin_used": "PersonalPinUsed",
        "avg_call_duration": "AvgCallDuration",
        "avg_data_usage": "AvgDataUsage",
        "avg_cost": "AvgCost",
    }
    return replacements.get(field_name, field_name)


def load_qoe_dataset(source: DatasetSource) -> TrainingDataset:
    features: list[list[float]] = []
    labels: list[float] = []
    for row in iter_source_rows(source):
        record = SourceRecord(row)
        features.append(
            [
                _float(record, "latitude"),
                _float(record, "longitude"),
                _encoded_category(record, "season", SEASON_ENCODING),
                _encoded_category(record, "weather", WEATHER_ENCODING),
            ]
        )
        score = _float(record, "qoe_score")
        if not 0.0 <= score <= 10.0:
            raise ValueError(f"qoe_score must be between 0 and 10, received {score}")
        features[-1].extend([])
        labels.append(score)
    if not features:
        raise ValueError("QoE source is empty")
    return TrainingDataset(
        features=np.asarray(features, dtype=np.float32),
        labels=np.asarray(labels, dtype=np.float32),
        feature_names=QOE_FEATURE_NAMES,
        source=source,
        row_count=len(features),
    )


def split_dataset(
    dataset: TrainingDataset,
    *,
    test_size: float,
    random_state: int,
) -> SplitDataset:
    row_numbers = np.arange(dataset.row_count)
    indices_train, indices_test = train_test_split(
        row_numbers,
        test_size=test_size,
        random_state=random_state,
    )
    return SplitDataset(
        train_features=dataset.features[indices_train],
        test_features=dataset.features[indices_test],
        train_labels=dataset.labels[indices_train],
        test_labels=dataset.labels[indices_test],
        feature_names=dataset.feature_names,
        source=dataset.source,
        train_row_numbers=tuple(int(index) for index in indices_train),
        test_row_numbers=tuple(int(index) for index in indices_test),
    )


DatasetKind = Literal["churn", "fraud", "qoe"]
