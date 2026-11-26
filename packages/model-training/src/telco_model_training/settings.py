from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field, model_validator


class ChurnTrainingConfig(BaseModel):
    model_id: str = "telco-churn-lightgbm"
    model_version: str = "1"
    n_estimators: int = Field(default=200, ge=1)
    learning_rate: float = Field(default=0.05, gt=0.0, le=1.0)
    max_depth: int = Field(default=7, ge=1)
    num_leaves: int = Field(default=31, ge=2)
    min_child_samples: int = Field(default=20, ge=1)
    random_state: int = 42
    n_jobs: int = 1


class FraudTrainingConfig(BaseModel):
    model_id: str = "telco-fraud-sklearn"
    model_version: str = "1"
    n_estimators: int = Field(default=200, ge=1)
    max_depth: int = Field(default=100, ge=1)
    min_samples_split: int = Field(default=10, ge=2)
    min_samples_leaf: int = Field(default=2, ge=1)
    random_state: int = 42
    n_jobs: int = 1


class QoeTrainingConfig(BaseModel):
    model_id: str = "telco-qoe-starlink"
    model_version: str = "1"
    epochs: int = Field(default=200, ge=1)
    batch_size: int = Field(default=128, ge=1)
    learning_rate: float = Field(default=0.001, gt=0.0, le=1.0)
    num_heads: int = Field(default=4, ge=1)
    dim_feedforward: int = Field(default=128, ge=1)
    dropout: float = Field(default=0.1, ge=0.0, lt=1.0)
    num_layers: int = Field(default=2, ge=1)
    random_state: int = 42
    score_min: float = 0.0
    score_max: float = 10.0


class TrainingSettings(BaseModel):
    output_dir: Path
    test_size: float = Field(default=0.2, gt=0.0, lt=1.0)
    random_seed: int = 42
    churn: ChurnTrainingConfig = ChurnTrainingConfig()
    fraud: FraudTrainingConfig = FraudTrainingConfig()
    qoe: QoeTrainingConfig = QoeTrainingConfig()
    key_prefix: str = Field(default="trained", min_length=1)

    @model_validator(mode="after")
    def synchronize_random_states(self) -> TrainingSettings:
        self.churn.random_state = self.random_seed
        self.fraud.random_state = self.random_seed
        self.qoe.random_state = self.random_seed
        return self


class PublicationSettings(BaseModel):
    bucket: str = Field(min_length=1)
    endpoint: str = Field(min_length=1)
    expected_endpoint: str = Field(min_length=1)
    region: str = Field(default="us-east-1", min_length=1)
    verify_ssl: bool = True
    wait_seconds: int = Field(default=300, ge=0)

    @model_validator(mode="after")
    def require_project_storage(self) -> PublicationSettings:
        if self.endpoint.rstrip("/") != self.expected_endpoint.rstrip("/"):
            raise ValueError(
                "training artifacts may only be published to the project-owned S3 endpoint: "
                f"{self.expected_endpoint}"
            )
        return self
