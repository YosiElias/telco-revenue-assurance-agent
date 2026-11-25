from __future__ import annotations

import os

from pydantic import BaseModel, Field, model_validator


class ApiSettings(BaseModel):
    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/telco", min_length=1
    )
    access_token: str = ""
    trust_oauth_proxy: bool = False
    churn_endpoint: str = "http://localhost:8080/v2/models/telco-churn-lightgbm/infer"
    churn_model_id: str = "telco-churn-lightgbm"
    churn_batch_size: int = Field(default=512, ge=1)
    fraud_endpoint: str = "http://localhost:8081/v2/models/telco-fraud-sklearn/infer"
    fraud_model_id: str = "telco-fraud-sklearn"
    fraud_batch_size: int = Field(default=1024, ge=1)
    qoe_endpoint: str = "http://localhost:8082/v2/models/telco-qoe-starlink/infer"
    qoe_model_id: str = "telco-qoe-starlink"
    qoe_batch_size: int = Field(default=1024, ge=1)
    prediction_timeout_seconds: float = Field(default=10.0, gt=0)
    ogx_endpoint: str = "http://localhost:8321"
    ogx_model_id: str = "meta-llama/Llama-3.1-8B-Instruct"
    chat_timeout_seconds: float = Field(default=120.0, gt=0)

    @model_validator(mode="after")
    def validate_authentication(self) -> ApiSettings:
        if not self.trust_oauth_proxy and not self.access_token:
            raise ValueError("access_token is required when trust_oauth_proxy is false")
        return self


def settings_from_env() -> ApiSettings:
    defaults = ApiSettings.model_fields
    trust_oauth_proxy = os.environ.get("TELCO_TRUST_OAUTH_PROXY", "false").lower() in {
        "1",
        "true",
        "yes",
    }
    settings = ApiSettings(
        database_url=os.environ.get("TELCO_DATABASE_URL", defaults["database_url"].default),
        access_token=os.environ.get("TELCO_API_ACCESS_TOKEN", ""),
        trust_oauth_proxy=trust_oauth_proxy,
        churn_endpoint=os.environ.get("TELCO_CHURN_ENDPOINT", defaults["churn_endpoint"].default),
        churn_model_id=os.environ.get("TELCO_CHURN_MODEL_ID", defaults["churn_model_id"].default),
        churn_batch_size=int(os.environ.get("TELCO_CHURN_BATCH_SIZE", "512")),
        fraud_endpoint=os.environ.get("TELCO_FRAUD_ENDPOINT", defaults["fraud_endpoint"].default),
        fraud_model_id=os.environ.get("TELCO_FRAUD_MODEL_ID", defaults["fraud_model_id"].default),
        fraud_batch_size=int(os.environ.get("TELCO_FRAUD_BATCH_SIZE", "1024")),
        qoe_endpoint=os.environ.get("TELCO_QOE_ENDPOINT", defaults["qoe_endpoint"].default),
        qoe_model_id=os.environ.get("TELCO_QOE_MODEL_ID", defaults["qoe_model_id"].default),
        qoe_batch_size=int(os.environ.get("TELCO_QOE_BATCH_SIZE", "1024")),
        prediction_timeout_seconds=float(os.environ.get("TELCO_PREDICTION_TIMEOUT_SECONDS", "10")),
        ogx_endpoint=os.environ.get("TELCO_OGX_ENDPOINT", defaults["ogx_endpoint"].default),
        ogx_model_id=os.environ.get("TELCO_OGX_MODEL_ID", defaults["ogx_model_id"].default),
        chat_timeout_seconds=float(os.environ.get("TELCO_CHAT_TIMEOUT_SECONDS", "120")),
    )
    return settings
