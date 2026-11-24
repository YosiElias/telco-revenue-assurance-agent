from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class DatasetSource(BaseModel):
    profile: Literal["fixture", "full"]
    repo_id: str | None = None
    revision: str | None = None
    filename: str | None = None
    local_path: Path | None = None

    @model_validator(mode="after")
    def validate_profile(self) -> DatasetSource:
        if self.profile == "full":
            missing = [
                name
                for name, value in (
                    ("repo_id", self.repo_id),
                    ("revision", self.revision),
                    ("filename", self.filename),
                )
                if not value
            ]
            if missing:
                raise ValueError(f"full source requires {', '.join(missing)}")
        elif not self.local_path:
            raise ValueError("fixture source requires local_path")
        return self


class SeedSettings(BaseModel):
    database_url: str = Field(min_length=1)
    churn_source: DatasetSource
    qoe_source: DatasetSource
    rafm_source: DatasetSource
    profile: Literal["fixture", "full"]
    random_seed: int = 42
    qoe_churn_coupling: float = Field(default=0.75, ge=0.0, le=1.0)
    schema_wait_timeout_seconds: int = Field(default=300, gt=0)
    batch_size: int = Field(default=5_000, gt=0)

    @model_validator(mode="after")
    def validate_profiles(self) -> SeedSettings:
        for name in ("churn_source", "qoe_source", "rafm_source"):
            if getattr(self, name).profile != self.profile:
                raise ValueError(f"{name}.profile must match profile")
        return self


FULL_CHURN_SOURCE = DatasetSource(
    profile="full",
    repo_id="Omer1234567/telco-churn-synthetic",
    revision="69a99a035871d404e76b3d3c241b149bf9f497a8",
    filename="synthetic_customer_data_evenly_distributed.csv",
)
FULL_QOE_SOURCE = DatasetSource(
    profile="full",
    repo_id="fenar/starlink",
    revision="27941f466ccf12a15f91d22b5dd2247806b767d1",
    filename="starlink_data.csv",
)
FULL_RAFM_SOURCE = DatasetSource(
    profile="full",
    repo_id="fenar/revenue_assurance",
    revision="c80ac8cd7a60bbdead8f756bbb2481072cf1b345",
    filename="telecom_revass_data.csv.xz",
)


def full_seed_settings(database_url: str) -> SeedSettings:
    return SeedSettings(
        database_url=database_url,
        churn_source=FULL_CHURN_SOURCE,
        qoe_source=FULL_QOE_SOURCE,
        rafm_source=FULL_RAFM_SOURCE,
        profile="full",
    )


def fixture_seed_settings(
    database_url: str,
    churn_path: str | Path,
    qoe_path: str | Path,
    rafm_path: str | Path,
    **kwargs: object,
) -> SeedSettings:
    return SeedSettings(
        database_url=database_url,
        churn_source=DatasetSource(profile="fixture", local_path=Path(churn_path)),
        qoe_source=DatasetSource(profile="fixture", local_path=Path(qoe_path)),
        rafm_source=DatasetSource(profile="fixture", local_path=Path(rafm_path)),
        profile="fixture",
        **kwargs,
    )
