"""Unwrap and publish tests for the fraud training publish step.

Runs in the workspace venv (no joblib/boto3/kfp needed: the unwrap logic is
pure and the upload mechanics are exercised against a fake S3 client). The
pipeline runner, the joblib-backed artifact writing and the boto3 wiring run
inside the fraud training image; these tests pin the decisions that must not
drift — envelope detection, the uploaded key set, and byte verification.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

PUBLISH_PATH = Path(__file__).resolve().parents[1] / "publish.py"


def load_publish() -> ModuleType:
    """Import the publish module directly from its file (no package needed)."""
    spec = importlib.util.spec_from_file_location("fraud_publish_module", PUBLISH_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeEstimator:
    """The predict/predict_proba surface MLServer requires of the artifact."""

    def predict(self, rows: list[object]) -> list[int]:
        return [0 for _ in rows]

    def predict_proba(self, rows: list[object]) -> list[list[float]]:
        return [[0.5, 0.5] for _ in rows]


class FakeBody:
    """Bytes-like get_object body."""

    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload


class FakeS3Client:
    """In-memory S3 client for publish_files; optionally corrupts read-backs."""

    def __init__(self, corrupt: bool = False) -> None:
        self.objects: dict[str, bytes] = {}
        self.corrupt = corrupt

    def put_object(self, Bucket: str, Key: str, Body: bytes) -> None:
        self.objects[f"{Bucket}/{Key}"] = Body

    def get_object(self, Bucket: str, Key: str) -> dict[str, FakeBody]:
        payload = self.objects[f"{Bucket}/{Key}"]
        if self.corrupt:
            payload = payload + b"corrupted"
        return {"Body": FakeBody(payload)}


def test_unwrap_tuple_returns_bare_estimator_and_features() -> None:
    publish = load_publish()
    estimator = FakeEstimator()
    features = ["Call_Duration", "Data_Usage", "Plan_Type_prepaid"]
    unwrapped, names = publish.unwrap_payload((estimator, features))
    assert unwrapped is estimator
    assert names == features


def test_unwrap_dict_with_model_key() -> None:
    publish = load_publish()
    estimator = FakeEstimator()
    unwrapped, names = publish.unwrap_payload({"model": estimator, "feature_names": ["a", "b"]})
    assert unwrapped is estimator
    assert names == ["a", "b"]


@pytest.mark.parametrize(
    "payload",
    [
        "not-an-envelope",
        42,
        ["model", ["features"]],
        ("model", "features"),
    ],
)
def test_unwrap_rejects_unrecognized_envelopes(payload: object) -> None:
    publish = load_publish()
    with pytest.raises(publish.PublishError):
        publish.unwrap_payload(payload)


def test_unwrap_rejects_payload_without_estimator_surface() -> None:
    publish = load_publish()
    with pytest.raises(publish.PublishError):
        publish.unwrap_payload((object(), ["a"]))


def test_unwrap_rejects_missing_feature_names() -> None:
    publish = load_publish()
    estimator = FakeEstimator()
    with pytest.raises(publish.PublishError):
        publish.unwrap_payload({"model": estimator, "feature_names": None})
    with pytest.raises(publish.PublishError):
        publish.unwrap_payload((estimator, []))


def test_publish_files_uploads_exactly_the_artifact_key_set(tmp_path: Path) -> None:
    publish = load_publish()
    staging = tmp_path / "fraud-rf"
    staging.mkdir()
    (staging / "fraud-rf.joblib").write_bytes(b"estimator-bytes")
    (staging / "model-settings.json").write_text("{}", encoding="utf-8")
    (staging / "features.json").write_text("[]", encoding="utf-8")

    client = FakeS3Client()
    uploaded = publish.publish_files(
        client,
        [
            staging / "fraud-rf.joblib",
            staging / "model-settings.json",
            staging / "features.json",
        ],
        bucket="models",
        prefix="fraud-rf",
    )

    assert uploaded == [
        "fraud-rf/fraud-rf.joblib",
        "fraud-rf/model-settings.json",
        "fraud-rf/features.json",
    ]
    assert set(client.objects) == {
        "models/fraud-rf/fraud-rf.joblib",
        "models/fraud-rf/model-settings.json",
        "models/fraud-rf/features.json",
    }


def test_publish_files_fails_on_byte_verification_mismatch(tmp_path: Path) -> None:
    publish = load_publish()
    artifact = tmp_path / "fraud-rf.joblib"
    artifact.write_bytes(b"estimator-bytes")
    with pytest.raises(publish.PublishError):
        publish.publish_files(FakeS3Client(corrupt=True), [artifact], "models", "fraud-rf")


def test_publish_files_fails_on_empty_file_set() -> None:
    publish = load_publish()
    with pytest.raises(publish.PublishError):
        publish.publish_files(FakeS3Client(), [], "models", "fraud-rf")
