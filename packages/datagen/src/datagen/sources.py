"""HuggingFace source download and empirical-class extraction.

The three source datasets (churn, RAFM, Starlink) are downloaded at run time
inside the seed Job — never baked into the image — through a bounded
retry-with-backoff wrapper so a transient HuggingFace 429/503 does not kill
the Job (``backoffLimit`` is the last resort, not the retry policy).

The loader is an injectable callable per dataset: production passes ``None``
and gets the real ``datasets.load_dataset`` download; tests pass stub loaders
returning reduced-scale frames, so no test touches the network. Everything the
generator needs to know about the sources' value distributions (season/weather
classes, the coordinate pool, plan-type split, per-class QoE) is extracted
here, deterministically, in one place.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import cast

import numpy as np
import pandas as pd

from common.errors import ValidationError
from common.resilience import retry_with_backoff
from datagen.settings import DatagenSettings

#: Bounded retry for HuggingFace downloads: 4 attempts with exponential
#: backoff (2s, 4s, 8s, capped at 30s). Exhausted retries propagate and the
#: Job exits non-zero; it never retries forever.
HF_RETRY_ATTEMPTS = 4
HF_RETRY_BASE_DELAY_SECONDS = 2.0
HF_RETRY_MAX_DELAY_SECONDS = 30.0

#: Source columns the generator consumes. A source frame missing any of them
#: is a dataset-schema drift: fail loudly, naming the dataset and column,
#: rather than generating from a misunderstood frame.
CHURN_REQUIRED_COLUMNS: tuple[str, ...] = (
    "CustomerID",
    "BillingCycleStart",
    "BillingCycleEnd",
    "PaymentDueDate",
    "LastInteractionDate",
    "PaymentStatus",
    "PrimaryIssueType",
    "SupportChannel",
    "TotalBillAmount",
    "HasChurned",
    # The churn model's remaining trained-on features: every column the
    # store must carry for prediction.
    "CallMinutes",
    "DataUsageGB",
    "SMSCount",
    "InternetSessions",
    "LateFee",
    "DiscountsApplied",
    "SupportInteractionCount",
    "ResolutionTimeMinutes",
    "SatisfactionScore",
    "EscalationFlag",
)
RAFM_REQUIRED_COLUMNS: tuple[str, ...] = (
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
STARLINK_REQUIRED_COLUMNS: tuple[str, ...] = (
    "latitude",
    "longitude",
    "season",
    "weather",
    "qoe_score",
)

#: Loader roles accepted by :func:`fetch_source_frames`.
LOADER_ROLES: frozenset[str] = frozenset({"churn", "rafm", "starlink"})

#: A dataset loader: dataset id -> materialized frame. Sync on purpose (the
#: ``datasets`` library is sync); the retry wrapper moves it off the event loop.
DatasetLoader = Callable[[str], pd.DataFrame]


def _load_hf_dataset(dataset_id: str) -> pd.DataFrame:
    """Download one HuggingFace dataset and materialize it as a frame."""
    import datasets  # type: ignore[import-untyped]

    split = datasets.load_dataset(dataset_id, split="train")
    return cast(pd.DataFrame, split.to_pandas())


@dataclass(frozen=True)
class SourceFrames:
    """The three materialized source datasets, store-relevant columns checked."""

    churn: pd.DataFrame
    rafm: pd.DataFrame
    starlink: pd.DataFrame


@dataclass(frozen=True)
class EmpiricalClasses:
    """Empirical value distributions extracted from the source frames.

    Class lists are alphabetically sorted (never frequency- or hash-ordered)
    so every consumer is deterministic across processes and PYTHONHASHSEED
    values. Probabilities line up with the sorted class lists.
    """

    seasons: tuple[str, ...]
    season_probabilities: np.ndarray
    weathers: tuple[str, ...]
    weather_probabilities: np.ndarray
    #: Mean QoE score per weather class — the data-derived definition of which
    #: classes are "poor QoE" (below the population mean).
    weather_mean_qoe: dict[str, float]
    #: The empirically worst weather class (lowest mean QoE score).
    worst_weather: str
    #: Original Starlink coordinate pairs (latitude, longitude), source order.
    coordinates: np.ndarray
    plan_types: tuple[str, ...]
    plan_probabilities: np.ndarray


def _require_columns(frame: pd.DataFrame, columns: tuple[str, ...], dataset_id: str) -> None:
    """Fail with a named, actionable error when a source frame is missing columns."""
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        message = (
            f"dataset {dataset_id!r} is missing required columns {missing}; "
            "the upstream HuggingFace schema has drifted"
        )
        raise ValidationError(message)


async def fetch_source_frames(
    settings: DatagenSettings,
    *,
    loaders: Mapping[str, DatasetLoader] | None = None,
) -> SourceFrames:
    """Fetch the three source frames, each under bounded retry with backoff.

    ``loaders`` maps a role (``churn`` / ``rafm`` / ``starlink``) to a loader;
    roles without an entry use the real HuggingFace download. A loader that
    keeps failing past the retry budget propagates the last error.
    """
    resolved: dict[str, DatasetLoader] = dict(loaders) if loaders is not None else {}
    unknown = sorted(set(resolved) - LOADER_ROLES)
    if unknown:
        message = (
            f"unknown dataset loader roles {unknown}; expected a subset of {sorted(LOADER_ROLES)}"
        )
        raise ValidationError(message)

    async def fetch(role: str, dataset_id: str) -> pd.DataFrame:
        loader = resolved.get(role, _load_hf_dataset)
        return await retry_with_backoff(
            lambda: asyncio.to_thread(loader, dataset_id),
            attempts=HF_RETRY_ATTEMPTS,
            base_delay=HF_RETRY_BASE_DELAY_SECONDS,
            max_delay=HF_RETRY_MAX_DELAY_SECONDS,
        )

    churn = await fetch("churn", settings.churn_dataset)
    rafm = await fetch("rafm", settings.rafm_dataset)
    starlink = await fetch("starlink", settings.starlink_dataset)

    _require_columns(churn, CHURN_REQUIRED_COLUMNS, settings.churn_dataset)
    _require_columns(rafm, RAFM_REQUIRED_COLUMNS, settings.rafm_dataset)
    _require_columns(starlink, STARLINK_REQUIRED_COLUMNS, settings.starlink_dataset)
    if churn.empty or rafm.empty or starlink.empty:
        message = "source datasets must be non-empty (got an empty frame)"
        raise ValidationError(message)
    return SourceFrames(churn=churn, rafm=rafm, starlink=starlink)


def _class_distribution(values: pd.Series) -> tuple[tuple[str, ...], np.ndarray]:
    """Sorted distinct non-null classes and their empirical probabilities."""
    counts = values.dropna().astype(str).value_counts()
    classes = tuple(sorted(counts.index))
    frequencies = np.array([float(counts[name]) for name in classes], dtype=float)
    return classes, frequencies / frequencies.sum()


def extract_empirical(starlink: pd.DataFrame, rafm: pd.DataFrame) -> EmpiricalClasses:
    """Extract every empirical distribution the generator samples from.

    Coordinates come out as the original (latitude, longitude) pairs — the
    generator only ever re-draws from this pool, never invents coordinates.
    The weather classes and their mean QoE define, from the data, which
    classes count as poor QoE for the regional coupling.
    """
    seasons, season_probabilities = _class_distribution(starlink["season"])
    weathers, weather_probabilities = _class_distribution(starlink["weather"])
    if len(seasons) == 0 or len(weathers) == 0:
        message = "the Starlink source carries no season/weather classes"
        raise ValidationError(message)

    weather_qoe = {
        str(name): float(score)
        for name, score in starlink.groupby("weather", sort=True)["qoe_score"].mean().items()
    }
    present = [weather for weather in weathers if weather in weather_qoe]
    worst_weather = min(present, key=lambda name: weather_qoe[name])

    plan_types, plan_probabilities = _class_distribution(rafm["Plan_Type"])
    if len(plan_types) == 0:
        message = "the RAFM source carries no Plan_Type classes"
        raise ValidationError(message)

    coordinates = starlink[["latitude", "longitude"]].to_numpy(dtype=float)
    return EmpiricalClasses(
        seasons=seasons,
        season_probabilities=season_probabilities,
        weathers=weathers,
        weather_probabilities=weather_probabilities,
        weather_mean_qoe=weather_qoe,
        worst_weather=worst_weather,
        coordinates=coordinates,
        plan_types=plan_types,
        plan_probabilities=plan_probabilities,
    )
