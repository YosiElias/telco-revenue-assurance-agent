from __future__ import annotations

import json
from pathlib import Path

from telco_data_store.settings import (
    FULL_CHURN_SOURCE,
    FULL_QOE_SOURCE,
    FULL_RAFM_SOURCE,
)
from telco_model_training.data import (
    load_churn_dataset,
    load_fraud_dataset,
    load_qoe_dataset,
    split_dataset,
)
from telco_model_training.models import train_churn, train_fraud, train_qoe
from telco_model_training.settings import TrainingSettings


def train_all_models(
    *,
    settings: TrainingSettings,
    churn_source=FULL_CHURN_SOURCE,
    fraud_source=FULL_RAFM_SOURCE,
    qoe_source=FULL_QOE_SOURCE,
) -> list:
    output_dir = Path(settings.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    churn_split = split_dataset(
        load_churn_dataset(churn_source),
        test_size=settings.test_size,
        random_state=settings.random_seed,
    )
    fraud_split = split_dataset(
        load_fraud_dataset(fraud_source),
        test_size=settings.test_size,
        random_state=settings.random_seed,
    )
    qoe_split = split_dataset(
        load_qoe_dataset(qoe_source),
        test_size=settings.test_size,
        random_state=settings.random_seed,
    )

    artifacts = [
        train_churn(
            churn_split,
            output_dir=output_dir,
            config=settings.churn,
            key_prefix=settings.key_prefix,
        ),
        train_fraud(
            fraud_split,
            output_dir=output_dir,
            config=settings.fraud,
            key_prefix=settings.key_prefix,
        ),
        train_qoe(
            qoe_split,
            output_dir=output_dir,
            config=settings.qoe,
            key_prefix=settings.key_prefix,
        ),
    ]
    report = {
        "schema_version": 1,
        "artifacts": [artifact.manifest for artifact in artifacts],
    }
    (output_dir / "training-report.json").write_text(
        json.dumps(report, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return artifacts
