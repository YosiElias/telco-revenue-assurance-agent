from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from sklearn.model_selection import train_test_split

from telco_data_store.settings import DatasetSource
from telco_data_store.sources import RawSourceRow, SourceRecord, iter_source_rows

CHURN_FEATURE_NAMES = (
    "CallMinutes",
    "DataUsageGB",
    "SMSCount",
    "InternetSessions",
    "TotalBillAmount",
    "PaymentStatus",
    "LateFee",
    "DiscountsApplied",
    "SupportInteractionCount",
    "PrimaryIssueType",
    "ResolutionTimeMinutes",
    "SatisfactionScore",
    "EscalationFlag",
    "SupportChannel",
)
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
PAYMENT_STATUS_ENCODING = {"paid": 0.0, "partial": 0.5, "unpaid": 1.0}
PRIMARY_ISSUE_TYPE_ENCODING = {
    "": 0.0,
    "billing": 0.7,
    "technical": 0.8,
    "service quality": 0.6,
}
SUPPORT_CHANNEL_ENCODING = {
    "": 0.0,
    "phone": 1.0,
    "chat": 0.5,
    "email": 0.2,
}
SEASON_ENCODING = {"winter": 0.0, "spring": 1.0, "summer": 2.0, "autumn": 3.0, "fall": 3.0}
WEATHER_ENCODING = {
    "clear": 0.0,
    "cloudy": 1.0,
    "dense_fog": 1.0,
    "light_rain": 1.0,
    "moderate_rain": 2.0,
    "rain": 2.0,
    "heavy_rain": 3.0,
    "snow": 3.0,
}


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


def _float(record: SourceRecord, *field_names: str) -> float:
    value = record.get(*field_names)
    if value is None:
        raise ValueError(f"required field {field_names[0]} is missing")
    try:
        parsed = float(value)
    except ValueError as error:
        raise ValueError(f"{field_names[0]} must be numeric") from error
    if not np.isfinite(parsed):
        raise ValueError(f"{field_names[0]} must be finite")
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


def _mapped_category(
    record: SourceRecord,
    field_name: str,
    encoding: dict[str, float],
) -> float:
    value = record.get(field_name)
    normalized = "" if value is None else value.strip().casefold()
    if normalized not in encoding:
        raise ValueError(f"{field_name} has no supported category: {value!r}")
    return encoding[normalized]


def _churn_label(record: SourceRecord) -> int:
    value = record.get("HasChurned")
    if value is None:
        raise ValueError("required field HasChurned is missing")
    return int(_boolean(value, "HasChurned"))


def load_churn_dataset(source: DatasetSource) -> TrainingDataset:
    features: list[list[float]] = []
    labels: list[int] = []
    for row in iter_source_rows(source):
        record = SourceRecord(row)
        row_features = [
            _float(record, "CallMinutes"),
            _float(record, "DataUsageGB"),
            _float(record, "SMSCount"),
            _float(record, "InternetSessions"),
            _float(record, "TotalBillAmount"),
            _mapped_category(record, "PaymentStatus", PAYMENT_STATUS_ENCODING),
            _float(record, "LateFee"),
            _float(record, "DiscountsApplied"),
            _float(record, "SupportInteractionCount"),
            _mapped_category(record, "PrimaryIssueType", PRIMARY_ISSUE_TYPE_ENCODING),
            _float(record, "ResolutionTimeMinutes"),
            _float(record, "SatisfactionScore"),
            _boolean(record.get("EscalationFlag") or "", "EscalationFlag"),
            _mapped_category(record, "SupportChannel", SUPPORT_CHANNEL_ENCODING),
        ]
        features.append(row_features)
        labels.append(_churn_label(record))
    if not features:
        raise ValueError("churn source is empty")
    return TrainingDataset(
        features=np.asarray(features, dtype=np.float32),
        labels=np.asarray(labels, dtype=np.int8),
        feature_names=CHURN_FEATURE_NAMES,
        source=source,
        row_count=len(features),
    )


def load_fraud_dataset(source: DatasetSource) -> TrainingDataset:
    features: list[list[float]] = []
    labels: list[int] = []
    for row in iter_source_rows(source):
        record = SourceRecord(row)
        row_features = [_encoded_category(record, "Plan_Type", PLAN_TYPE_ENCODING)]
        for field_name in FRAUD_FEATURE_NAMES[1:]:
            source_names = {
                "mobile_wallet_use": (
                    "mobile_wallet_use",
                    "mobilewallet_use",
                    "mobilewalletuse",
                )
            }.get(field_name, (field_name, field_name.replace("_", "")))
            if field_name in {"roaming_indicator", "mobile_wallet_use", "personal_pin_used"}:
                value = record.get(*source_names)
                if value is None:
                    raise ValueError(f"required field {field_name} is missing")
                row_features.append(_boolean(value, field_name))
            else:
                row_features.append(_float(record, *source_names))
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
        if source.profile == "full":
            score /= 10.0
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
