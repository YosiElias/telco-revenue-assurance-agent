from __future__ import annotations

from typing import Any

import lightgbm as lgb
import numpy as np
import onnxruntime as ort
import torch
from imblearn.ensemble import BalancedRandomForestClassifier
from onnx import TensorProto, helper
from skl2onnx import convert_sklearn, update_registered_converter
from skl2onnx.common.data_types import FloatTensorType
from skl2onnx.operator_converters.random_forest import (
    convert_sklearn_random_forest_classifier,
)
from skl2onnx.shape_calculators.ensemble_shapes import (
    calculate_tree_classifier_output_shapes,
)
from sklearn.metrics import (
    accuracy_score,
    mean_absolute_error,
    mean_squared_error,
    r2_score,
    roc_auc_score,
)
from sklearn.preprocessing import StandardScaler
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

from telco_model_training.artifacts import ArtifactResult, sha256_file
from telco_model_training.data import SplitDataset
from telco_model_training.settings import (
    ChurnTrainingConfig,
    FraudTrainingConfig,
    QoeTrainingConfig,
)

update_registered_converter(
    BalancedRandomForestClassifier,
    "ImlearnBalancedRandomForestClassifier",
    calculate_tree_classifier_output_shapes,
    convert_sklearn_random_forest_classifier,
    options={
        "zipmap": [True, False, "columns"],
        "raw_scores": [True, False],
        "nocl": [True, False],
        "output_class_labels": [False, True],
        "decision_path": [True, False],
        "decision_leaf": [True, False],
    },
)


class StarlinkTransformer(nn.Module):
    def __init__(
        self,
        input_dim: int,
        *,
        num_heads: int,
        dim_feedforward: int,
        dropout: float,
        num_layers: int,
    ):
        super().__init__()
        if input_dim % num_heads != 0:
            raise ValueError("QoE Transformer input dimension must be divisible by num_heads")
        self.transformer = nn.TransformerEncoder(
            nn.TransformerEncoderLayer(
                d_model=input_dim,
                nhead=num_heads,
                dim_feedforward=dim_feedforward,
                dropout=dropout,
                batch_first=True,
            ),
            num_layers=num_layers,
        )
        self.fc = nn.Linear(input_dim, 1)

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        encoded = self.transformer(inputs)
        pooled = torch.mean(encoded, dim=1)
        return self.fc(pooled)


class ServingQoeModel(nn.Module):
    def __init__(self, model: StarlinkTransformer, scaler: StandardScaler):
        super().__init__()
        self.model = model
        self.register_buffer("mean", torch.tensor(scaler.mean_, dtype=torch.float32))
        self.register_buffer("scale", torch.tensor(scaler.scale_, dtype=torch.float32))

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        scaled = (inputs - self.mean) / self.scale
        score = self.model(scaled.unsqueeze(1)).squeeze(-1)
        return torch.sigmoid(score) * 10.0


def _manifest(
    *,
    model: str,
    model_id: str,
    model_version: str,
    artifact_format: str,
    key: str,
    checksum: str,
    split: SplitDataset,
    hyperparameters: dict[str, Any],
    metrics: dict[str, float],
    validation: dict[str, Any],
    categorical_encodings: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    source = split.source
    return {
        "schema_version": 1,
        "model": model,
        "model_id": model_id,
        "model_version": model_version,
        "artifact_format": artifact_format,
        "artifact_key": key,
        "checksum": checksum,
        "source": {
            "profile": source.profile,
            "repo_id": source.repo_id,
            "revision": source.revision,
            "filename": source.filename,
            "local_path": str(source.local_path) if source.local_path else None,
        },
        "feature_names": list(split.feature_names),
        "categorical_encodings": categorical_encodings or {},
        "hyperparameters": hyperparameters,
        "split": {
            "test_size": round(
                len(split.test_row_numbers)
                / max(len(split.train_row_numbers) + len(split.test_row_numbers), 1),
                12,
            ),
            "random_state": hyperparameters.get("random_state"),
            "train_rows": len(split.train_row_numbers),
            "test_rows": len(split.test_row_numbers),
        },
        "metrics": metrics,
        "validation": validation,
    }


def train_churn(
    split: SplitDataset,
    *,
    output_dir,
    config: ChurnTrainingConfig,
    key_prefix: str,
) -> ArtifactResult:
    model = lgb.LGBMClassifier(
        n_estimators=config.n_estimators,
        learning_rate=config.learning_rate,
        max_depth=config.max_depth,
        num_leaves=config.num_leaves,
        min_child_samples=config.min_child_samples,
        random_state=config.random_state,
        n_jobs=config.n_jobs,
        deterministic=True,
        force_row_wise=True,
        verbosity=-1,
    )
    model.fit(split.train_features, split.train_labels)
    probabilities = model.predict_proba(split.test_features)[:, 1]
    predictions = (probabilities >= 0.5).astype(int)
    metrics = {"accuracy": float(accuracy_score(split.test_labels, predictions))}
    if len(np.unique(split.test_labels)) == 2:
        metrics["roc_auc"] = float(roc_auc_score(split.test_labels, probabilities))
    validation = {
        "input": [float(value) for value in split.test_features[0]],
        "probability": float(probabilities[0]),
    }
    if not 0.0 <= validation["probability"] <= 1.0:
        raise ValueError("churn validation prediction is outside [0, 1]")

    artifact_path = output_dir / "churn-lightgbm-model.txt"
    model.booster_.save_model(
        str(artifact_path),
        num_iteration=model.booster_.best_iteration or None,
    )
    key = f"{key_prefix}/churn/{config.model_version}/lightgbm-model.txt"
    checksum = sha256_file(artifact_path)
    hyperparameters = config.model_dump(exclude={"model_id", "model_version"})
    manifest = _manifest(
        model="churn",
        model_id=config.model_id,
        model_version=config.model_version,
        artifact_format="lightgbm",
        key=key,
        checksum=checksum,
        split=split,
        hyperparameters=hyperparameters,
        metrics=metrics,
        validation=validation,
        categorical_encodings={
            "payment_status": {"paid": 0.0, "partial": 0.5, "unpaid": 1.0},
            "primary_issue_type": {
                "": 0.0,
                "billing": 0.7,
                "technical": 0.8,
                "service quality": 0.6,
            },
            "support_channel": {
                "": 0.0,
                "phone": 1.0,
                "chat": 0.5,
                "email": 0.2,
            },
        },
    )
    return ArtifactResult("churn", artifact_path, key, "lightgbm", checksum, manifest)


def train_fraud(
    split: SplitDataset,
    *,
    output_dir,
    config: FraudTrainingConfig,
    key_prefix: str,
) -> ArtifactResult:
    model = BalancedRandomForestClassifier(
        random_state=config.random_state,
        n_estimators=config.n_estimators,
        min_samples_split=config.min_samples_split,
        min_samples_leaf=config.min_samples_leaf,
        max_features="sqrt",
        max_depth=config.max_depth,
        bootstrap=True,
        sampling_strategy="all",
        replacement=True,
        n_jobs=config.n_jobs,
    )
    model.fit(split.train_features, split.train_labels)
    probabilities = model.predict_proba(split.test_features)[:, 1]
    predictions = (probabilities >= 0.5).astype(int)
    metrics = {"accuracy": float(accuracy_score(split.test_labels, predictions))}
    if len(np.unique(split.test_labels)) == 2:
        metrics["roc_auc"] = float(roc_auc_score(split.test_labels, probabilities))
    validation = {
        "input": [float(value) for value in split.test_features[0]],
        "probability": float(probabilities[0]),
    }
    if not 0.0 <= validation["probability"] <= 1.0:
        raise ValueError("fraud validation prediction is outside [0, 1]")

    artifact_path = output_dir / "fraud-balanced-random-forest.onnx"
    onnx_model = convert_sklearn(
        model,
        name=f"{config.model_id}-{config.model_version}",
        initial_types=[("INPUTS", FloatTensorType([None, len(split.feature_names)]))],
        options={BalancedRandomForestClassifier: {"zipmap": False}},
    )
    temporary_session = ort.InferenceSession(
        onnx_model.SerializeToString(), providers=["CPUExecutionProvider"]
    )
    probability_output = next(
        output
        for output in temporary_session.get_outputs()
        if len(output.shape) == 2
    )
    del onnx_model.graph.output[:]
    onnx_model.graph.output.append(
        helper.make_tensor_value_info(
            "OUTPUT",
            TensorProto.FLOAT,
            [None, *probability_output.shape[1:]],
        )
    )
    onnx_model.graph.node.append(
        helper.make_node(
            "Identity",
            [probability_output.name],
            ["OUTPUT"],
            name="fraud_probability_output",
        )
    )
    with artifact_path.open("wb") as handle:
        handle.write(onnx_model.SerializeToString())
    session = ort.InferenceSession(str(artifact_path), providers=["CPUExecutionProvider"])
    onnx_probabilities = session.run(
        None,
        {"INPUTS": split.test_features.astype(np.float32)},
    )[0]
    if not np.allclose(
        onnx_probabilities[:, -1], probabilities, rtol=1e-5, atol=1e-5
    ):
        raise ValueError("fraud ONNX output does not match BalancedRandomForest")

    key = f"{key_prefix}/fraud/{config.model_version}/balanced-random-forest.onnx"
    checksum = sha256_file(artifact_path)
    hyperparameters = config.model_dump(exclude={"model_id", "model_version"})
    manifest = _manifest(
        model="fraud",
        model_id=config.model_id,
        model_version=config.model_version,
        artifact_format="onnx",
        key=key,
        checksum=checksum,
        split=split,
        hyperparameters=hyperparameters,
        metrics=metrics,
        validation=validation,
        categorical_encodings={"plan_type": {"prepaid": 0.0, "postpaid": 1.0}},
    )
    return ArtifactResult("fraud", artifact_path, key, "onnx", checksum, manifest)


def train_qoe(
    split: SplitDataset,
    *,
    output_dir,
    config: QoeTrainingConfig,
    key_prefix: str,
) -> ArtifactResult:
    torch.manual_seed(config.random_state)
    scaler = StandardScaler()
    train_scaled = scaler.fit_transform(split.train_features)
    scaler.transform(split.test_features)
    model = StarlinkTransformer(
        len(split.feature_names),
        num_heads=config.num_heads,
        dim_feedforward=config.dim_feedforward,
        dropout=config.dropout,
        num_layers=config.num_layers,
    )
    generator = torch.Generator().manual_seed(config.random_state)
    loader = DataLoader(
        TensorDataset(
            torch.tensor(train_scaled, dtype=torch.float32),
            torch.tensor(split.train_labels, dtype=torch.float32).unsqueeze(1),
        ),
        batch_size=min(config.batch_size, len(train_scaled)),
        shuffle=True,
        generator=generator,
        num_workers=0,
    )
    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate)
    criterion = nn.MSELoss()
    model.train()
    for _epoch in range(config.epochs):
        for batch_features, batch_labels in loader:
            optimizer.zero_grad()
            predictions = model(batch_features.unsqueeze(1))
            loss = criterion(predictions, batch_labels)
            loss.backward()
            optimizer.step()

    serving_model = ServingQoeModel(model, scaler).eval()
    with torch.no_grad():
        test_scores = serving_model(torch.tensor(split.test_features, dtype=torch.float32)).numpy()
    mse = float(mean_squared_error(split.test_labels, test_scores))
    metrics = {
        "mse": mse,
        "rmse": float(np.sqrt(mse)),
        "mae": float(mean_absolute_error(split.test_labels, test_scores)),
        "r2": float(r2_score(split.test_labels, test_scores)),
    }
    validation = {
        "input": [float(value) for value in split.test_features[0]],
        "score": float(test_scores[0]),
    }
    if not config.score_min <= validation["score"] <= config.score_max:
        raise ValueError("QoE validation prediction is outside [0, 10]")

    artifact_path = output_dir / "qoe-starlink-model.onnx"
    torch.onnx.export(
        serving_model,
        torch.tensor(split.test_features[:1], dtype=torch.float32),
        str(artifact_path),
        export_params=True,
        opset_version=17,
        do_constant_folding=True,
        input_names=["INPUTS"],
        output_names=["OUTPUT"],
        dynamic_axes={"INPUTS": {0: "batch_size"}, "OUTPUT": {0: "batch_size"}},
        dynamo=False,
    )
    session = ort.InferenceSession(str(artifact_path), providers=["CPUExecutionProvider"])
    onnx_scores = session.run(
        None,
        {"INPUTS": split.test_features[:1].astype(np.float32)},
    )[0]
    if not np.allclose(onnx_scores, test_scores[:1], rtol=1e-5, atol=1e-5):
        raise ValueError("QoE ONNX output does not match the trained PyTorch model")

    key = f"{key_prefix}/qoe/{config.model_version}/starlink-model.onnx"
    checksum = sha256_file(artifact_path)
    hyperparameters = config.model_dump(exclude={"model_id", "model_version"})
    manifest = _manifest(
        model="qoe",
        model_id=config.model_id,
        model_version=config.model_version,
        artifact_format="onnx",
        key=key,
        checksum=checksum,
        split=split,
        hyperparameters=hyperparameters,
        metrics=metrics,
        validation=validation,
        categorical_encodings={
            "season": {
                "winter": 0.0,
                "spring": 1.0,
                "summer": 2.0,
                "autumn": 3.0,
                "fall": 3.0,
            },
            "weather": {"clear": 0.0, "cloudy": 1.0, "rain": 2.0, "snow": 3.0},
        },
    )
    return ArtifactResult("qoe", artifact_path, key, "onnx", checksum, manifest)
