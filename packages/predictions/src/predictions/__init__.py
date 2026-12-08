"""Prediction tools: ``predict_churn`` / ``predict_fraud`` / ``predict_qoe``.

Frozen domain I/O hiding the serving protocols (KServe V2 for churn and
fraud, Flask ``/predict`` for QoE) and the application data schema behind
``contracts/prediction-tools-api.md``. The backend imports the tool
functions, the lifecycle hooks, the settings class, and the shipped fake
from here — never from a submodule.
"""

from __future__ import annotations

from predictions.churn import predict_churn
from predictions.fake import FakePredictionTools
from predictions.fraud import predict_fraud
from predictions.models import (
    MAX_BATCH_SIZE,
    ChurnLabel,
    ChurnPrediction,
    FraudLabel,
    FraudPrediction,
    PredictionTools,
    QoePrediction,
    ToolStatus,
)
from predictions.qoe import predict_qoe
from predictions.runtime import (
    DataServiceFactory,
    set_prediction_data_service,
    start_prediction_clients,
    stop_prediction_clients,
)
from predictions.settings import PredictionSettings

__all__ = [
    "MAX_BATCH_SIZE",
    "ChurnLabel",
    "ChurnPrediction",
    "DataServiceFactory",
    "FakePredictionTools",
    "FraudLabel",
    "FraudPrediction",
    "PredictionSettings",
    "PredictionTools",
    "QoePrediction",
    "ToolStatus",
    "predict_churn",
    "predict_fraud",
    "predict_qoe",
    "set_prediction_data_service",
    "start_prediction_clients",
    "stop_prediction_clients",
]
