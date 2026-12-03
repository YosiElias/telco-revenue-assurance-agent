from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from botocore.exceptions import ClientError
from onnx import load as load_onnx

from telco_data_store.settings import DatasetSource
from telco_model_training.artifacts import ArtifactResult
from telco_model_training.data import (
    SplitDataset,
    load_churn_dataset,
    load_fraud_dataset,
    split_dataset,
)
from telco_model_training.models import train_fraud
from telco_model_training.publisher import ArtifactPublicationError, S3ArtifactPublisher
from telco_model_training.settings import (
    FraudTrainingConfig,
    PublicationSettings,
    TrainingSettings,
)
from telco_model_training.workflow import train_all_models

FIXTURES = Path(__file__).resolve().parents[2] / "data-store" / "tests" / "fixtures"


def _source(filename: str) -> DatasetSource:
    return DatasetSource(profile="fixture", local_path=FIXTURES / filename)


def _expanded_sources(output_dir: Path) -> tuple[DatasetSource, DatasetSource, DatasetSource]:
    churn_path = FIXTURES / "churn-upstream.csv"
    fraud_path = output_dir / "rafm-expanded.csv"
    fraud_lines = (FIXTURES / "rafm.csv").read_text().splitlines()
    fraud_path.write_text(
        "\n".join([fraud_lines[0], *fraud_lines[1:] * 2]) + "\n", encoding="utf-8"
    )
    qoe_path = output_dir / "qoe-expanded.csv"
    qoe_lines = (FIXTURES / "qoe.csv").read_text().splitlines()
    qoe_path.write_text(
        "\n".join([qoe_lines[0], *qoe_lines[1:] * 2]) + "\n", encoding="utf-8"
    )
    return (
        DatasetSource(profile="fixture", local_path=churn_path),
        DatasetSource(profile="fixture", local_path=fraud_path),
        DatasetSource(profile="fixture", local_path=qoe_path),
    )


def _settings(output_dir: Path) -> TrainingSettings:
    return TrainingSettings(
        output_dir=output_dir,
        test_size=0.2,
        random_seed=42,
        churn={
            "n_estimators": 5,
            "max_depth": 2,
            "num_leaves": 2,
            "min_child_samples": 1,
        },
        fraud={
            "n_estimators": 5,
            "max_depth": 2,
            "min_samples_split": 2,
            "min_samples_leaf": 1,
        },
        qoe={
            "epochs": 2,
            "batch_size": 2,
            "num_heads": 1,
            "dim_feedforward": 8,
            "dropout": 0.0,
        },
    )


def test_dataset_loading_and_split_are_deterministic() -> None:
    source = _source("churn-upstream.csv")
    first = split_dataset(load_churn_dataset(source), test_size=0.2, random_state=42)
    second = split_dataset(load_churn_dataset(source), test_size=0.2, random_state=42)

    assert first.feature_names == (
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
    assert "Plan_Type" not in first.feature_names
    assert first.train_row_numbers == second.train_row_numbers
    assert first.test_row_numbers == second.test_row_numbers
    assert np.array_equal(first.train_features, second.train_features)
    assert np.array_equal(first.train_labels, second.train_labels)


def test_all_models_train_validate_and_record_provenance(tmp_path: Path) -> None:
    churn_source, fraud_source, qoe_source = _expanded_sources(tmp_path)
    artifacts = train_all_models(
        settings=_settings(tmp_path),
        churn_source=churn_source,
        fraud_source=fraud_source,
        qoe_source=qoe_source,
    )

    by_model = {artifact.model: artifact for artifact in artifacts}
    assert by_model["churn"].format == "lightgbm"
    assert by_model["churn"].key == "trained/churn/1/lightgbm-model.txt"
    assert by_model["fraud"].format == "onnx"
    assert by_model["fraud"].key == "trained/fraud/1/balanced-random-forest.onnx"
    assert by_model["qoe"].format == "onnx"
    assert by_model["qoe"].key == "trained/qoe/1/starlink-model.onnx"

    for artifact in artifacts:
        assert len(artifact.checksum) == 64
        assert artifact.manifest["feature_names"]
        assert artifact.manifest["source"]["revision"] is None
        assert artifact.manifest["validation"]

    report = json.loads((tmp_path / "training-report.json").read_text())
    assert {item["model"] for item in report["artifacts"]} == {"churn", "fraud", "qoe"}


def test_fraud_onnx_validation_compares_full_test_batch(tmp_path: Path) -> None:
    split = SplitDataset(
        train_features=np.asarray([[0.0, 0.0], [0.0, 0.0], [1.0, 1.0], [1.0, 1.0]]),
        test_features=np.asarray([[0.0, 0.0], [1.0, 1.0]]),
        train_labels=np.asarray([0, 0, 1, 1]),
        test_labels=np.asarray([0, 1]),
        feature_names=("first", "second"),
        source=_source("rafm.csv"),
        train_row_numbers=(1, 2, 3, 4),
        test_row_numbers=(5, 6),
    )

    artifact = train_fraud(
        split,
        output_dir=tmp_path,
        config=FraudTrainingConfig(
            n_estimators=3,
            max_depth=2,
            min_samples_split=2,
            min_samples_leaf=1,
        ),
        key_prefix="trained",
    )

    assert artifact.path == tmp_path / "fraud-balanced-random-forest.onnx"


def test_fraud_onnx_serialization_is_deterministic(tmp_path: Path) -> None:
    split = split_dataset(
        load_fraud_dataset(_source("rafm.csv")), test_size=0.2, random_state=42
    )
    config = FraudTrainingConfig(
        n_estimators=3,
        max_depth=2,
        min_samples_split=2,
        min_samples_leaf=1,
    )
    first_output = tmp_path / "first"
    second_output = tmp_path / "second"
    first_output.mkdir()
    second_output.mkdir()

    first = train_fraud(
        split,
        output_dir=first_output,
        config=config,
        key_prefix="trained",
    )
    second = train_fraud(
        split,
        output_dir=second_output,
        config=config,
        key_prefix="trained",
    )
    first_model = load_onnx(first.path)
    second_model = load_onnx(second.path)

    assert first.path.read_bytes() == second.path.read_bytes()
    assert first.checksum == second.checksum
    assert first.manifest == second.manifest
    assert first_model.graph.name == "telco-fraud-sklearn-1"
    assert second_model.graph.name == "telco-fraud-sklearn-1"


class _BytesBody:
    def __init__(self, body: bytes):
        self.body = body

    def read(self, *_args: object) -> bytes:
        value = self.body
        self.body = b""
        return value


class FakeS3Client:
    def __init__(self):
        self.objects: dict[str, dict[str, object]] = {}
        self.created_buckets: list[str] = []

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return self.objects[Key]

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "GetObject")
        item = dict(self.objects[Key])
        item["Body"] = _BytesBody(item["Body"])
        return item

    def put_object(
        self, *, Bucket: str, Key: str, Body: bytes, **kwargs: object
    ) -> None:
        self.objects[Key] = {
            "Body": Body,
            "Metadata": kwargs.get("Metadata", {}),
        }

    def create_bucket(self, *, Bucket: str) -> None:
        self.created_buckets.append(Bucket)

    def head_bucket(self, *, Bucket: str) -> None:
        raise ClientError({"Error": {"Code": "404"}}, "HeadBucket")


def test_publisher_is_immutable_and_verifies_identical_artifacts(tmp_path: Path) -> None:
    publisher = S3ArtifactPublisher(
        PublicationSettings(
            bucket="telco-models",
            endpoint="http://telco-model-storage:7480",
            expected_endpoint="http://telco-model-storage:7480",
            wait_seconds=0,
        )
    )
    publisher.client = FakeS3Client()
    churn_source, fraud_source, qoe_source = _expanded_sources(tmp_path)
    artifact = train_all_models(
        settings=_settings(tmp_path),
        churn_source=churn_source,
        fraud_source=fraud_source,
        qoe_source=qoe_source,
    )[0]

    assert publisher.publish(artifact) == "published"
    assert publisher.publish(artifact) == "verified"

    conflicting = ArtifactResult(
        artifact.model,
        artifact.path,
        artifact.key,
        artifact.format,
        artifact.checksum,
        artifact.manifest | {"model_version": "2"},
    )
    try:
        publisher.publish(conflicting)
    except ArtifactPublicationError as error:
        assert "refusing to overwrite different provenance" in str(error)
    else:
        raise AssertionError("publisher accepted conflicting provenance")


def test_publisher_verifies_freshly_retrained_deterministic_artifact(
    tmp_path: Path,
) -> None:
    split = split_dataset(
        load_fraud_dataset(_source("rafm.csv")), test_size=0.2, random_state=42
    )
    config = FraudTrainingConfig(
        n_estimators=3,
        max_depth=2,
        min_samples_split=2,
        min_samples_leaf=1,
    )
    first_output = tmp_path / "first"
    second_output = tmp_path / "second"
    first_output.mkdir()
    second_output.mkdir()
    first = train_fraud(
        split,
        output_dir=first_output,
        config=config,
        key_prefix="trained",
    )
    second = train_fraud(
        split,
        output_dir=second_output,
        config=config,
        key_prefix="trained",
    )
    publisher = S3ArtifactPublisher(
        PublicationSettings(
            bucket="telco-models",
            endpoint="http://telco-model-storage:7480",
            expected_endpoint="http://telco-model-storage:7480",
            wait_seconds=0,
        )
    )
    publisher.client = FakeS3Client()

    assert publisher.publish(first) == "published"
    assert publisher.publish(second) == "verified"


def test_publication_rejects_external_storage() -> None:
    try:
        PublicationSettings(
            bucket="external",
            endpoint="https://external.example",
            expected_endpoint="http://telco-model-storage:7480",
        )
    except ValueError as error:
        assert "project-owned S3 endpoint" in str(error)
    else:
        raise AssertionError("external S3 endpoint was accepted")


def test_publisher_creates_missing_project_bucket() -> None:
    publisher = S3ArtifactPublisher(
        PublicationSettings(
            bucket="telco-models",
            endpoint="http://telco-model-storage:7480",
            expected_endpoint="http://telco-model-storage:7480",
            wait_seconds=0,
        )
    )
    publisher.client = FakeS3Client()

    publisher.wait_for_bucket()

    assert publisher.client.created_buckets == ["telco-models"]
