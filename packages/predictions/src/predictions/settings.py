"""Pydantic settings for the prediction tools.

Import succeeds with every variable unset; ``PredictionSettings`` is
instantiated inside ``start_prediction_clients`` (startup, never import) so a
missing endpoint variable fails there with an error naming it — never as a
``None`` URL at the first prediction. Endpoint URLs are cluster
configuration rendered from Helm values, never user input.
"""

from __future__ import annotations

from pydantic import Field

from common.settings import BaseAppSettings


class PredictionSettings(BaseAppSettings):
    """Endpoint, timeout, cache, and serving-version settings.

    See ``contracts/prediction-tools-api.md`` §4 for the variable table.
    """

    churn_inference_url: str
    fraud_inference_url: str
    qoe_inference_url: str
    prediction_timeout_seconds: float = Field(default=30.0, gt=0.0)
    prediction_cache_ttl_seconds: float = Field(default=3600.0, ge=0.0)
    prediction_cache_max_entries: int = Field(default=10000, ge=1)
    model_serving_version: str = "1"
