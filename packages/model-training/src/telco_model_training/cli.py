from __future__ import annotations

import argparse
import os
from pathlib import Path

from telco_data_store.settings import (
    FULL_CHURN_SOURCE,
    FULL_QOE_SOURCE,
    FULL_RAFM_SOURCE,
)
from telco_model_training.publisher import S3ArtifactPublisher
from telco_model_training.settings import PublicationSettings, TrainingSettings
from telco_model_training.workflow import train_all_models


def main() -> None:
    parser = argparse.ArgumentParser(description="Train and publish the three telco models")
    parser.add_argument("--output-dir", type=Path, default=Path("/tmp/telco-models"))
    parser.add_argument("--random-seed", type=int, default=42)
    parser.add_argument("--test-size", type=float, default=0.2)
    parser.add_argument("--churn-version", default=os.environ.get("CHURN_MODEL_VERSION", "1"))
    parser.add_argument("--fraud-version", default=os.environ.get("FRAUD_MODEL_VERSION", "1"))
    parser.add_argument("--qoe-version", default=os.environ.get("QOE_MODEL_VERSION", "1"))
    parser.add_argument("--key-prefix", default=os.environ.get("MODEL_KEY_PREFIX", "trained"))
    parser.add_argument("--qoe-epochs", type=int, default=int(os.environ.get("QOE_EPOCHS", "200")))
    parser.add_argument(
        "--qoe-batch-size", type=int, default=int(os.environ.get("QOE_BATCH_SIZE", "128"))
    )
    parser.add_argument(
        "--qoe-learning-rate",
        type=float,
        default=float(os.environ.get("QOE_LEARNING_RATE", "0.001")),
    )
    parser.add_argument("--publish", action="store_true")
    arguments = parser.parse_args()

    settings = TrainingSettings(
        output_dir=arguments.output_dir,
        test_size=arguments.test_size,
        random_seed=arguments.random_seed,
        key_prefix=arguments.key_prefix,
        churn={"model_version": arguments.churn_version},
        fraud={"model_version": arguments.fraud_version},
        qoe={
            "model_version": arguments.qoe_version,
            "epochs": arguments.qoe_epochs,
            "batch_size": arguments.qoe_batch_size,
            "learning_rate": arguments.qoe_learning_rate,
        },
    )
    artifacts = train_all_models(
        settings=settings,
        churn_source=FULL_CHURN_SOURCE,
        fraud_source=FULL_RAFM_SOURCE,
        qoe_source=FULL_QOE_SOURCE,
    )
    if not arguments.publish:
        return

    endpoint = os.environ["S3_ENDPOINT"]
    publication_settings = PublicationSettings(
        bucket=os.environ["MODEL_STORAGE_BUCKET"],
        endpoint=endpoint,
        expected_endpoint=os.environ["TELCO_EXPECTED_S3_ENDPOINT"],
        region=os.environ.get("AWS_REGION", "us-east-1"),
        verify_ssl=os.environ.get("S3_VERIFY_SSL", "true").casefold() != "false",
        wait_seconds=int(os.environ.get("MODEL_STORAGE_WAIT_SECONDS", "300")),
    )
    publisher = S3ArtifactPublisher(publication_settings)
    publisher.wait_for_bucket()
    statuses = {artifact.model: publisher.publish(artifact) for artifact in artifacts}
    print(statuses)


if __name__ == "__main__":
    main()
