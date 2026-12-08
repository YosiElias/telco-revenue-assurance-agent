"""Post-training publish step for the churn model.

Runs inside the churn training Job after ``jupyter nbconvert --execute`` has
trained the notebook: it unwraps the Telco-AIX ``(model, feature_names)``
tuple, writes the bare estimator plus ``model-settings.json`` and
``features.json`` into a staging directory, and uploads exactly that file set
to ``s3://<bucket>/<prefix>`` with byte-for-byte read-back verification.

The S4 prefix becomes the KServe ``storageUri`` for InferenceService
``churn-lgbm``, so the prefix must end up containing exactly
``churn-lgbm.joblib``, ``model-settings.json`` and ``features.json`` — the
notebook also trains a BalancedRandomForest baseline whose artifact is
deliberately NOT promoted (the notebook saves two models; only the LightGBM
one is served).

Credentials and the endpoint arrive as environment variables
(``AWS_ENDPOINT_URL``, ``AWS_ACCESS_KEY_ID``, ``AWS_SECRET_ACCESS_KEY``,
``AWS_DEFAULT_REGION``); nothing here is cluster-aware.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections.abc import Iterable, Sequence
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
LOGGER = logging.getLogger("churn-publish")

#: Storage liveness wait: bounded, matching the pinned upload mechanics
#: (90 attempts x 2s) so a slow RGW start does not fail the Job instantly.
STORAGE_WAIT_ATTEMPTS = 90
STORAGE_WAIT_DELAY_SECONDS = 2.0

MODEL_NAME = "churn-lgbm"
MODEL_SETTINGS_IMPLEMENTATION = "mlserver_sklearn.SKLearnModel"


class PublishError(RuntimeError):
    """A publish step failure; the Job exits non-zero when this escapes."""


def unwrap_payload(payload: object) -> tuple[object, list[str]]:
    """Return ``(estimator, feature_names)`` from a training artifact envelope.

    Accepts the Telco-AIX tuple form ``(model, feature_names)`` and the
    dict-with-``model``-key form; anything else fails the step loudly (an
    envelope we do not recognize must never be served positionally). The
    estimator must expose ``predict``/``predict_proba`` and the feature names
    must be a non-empty list — ``features.json`` is part of the serving
    contract (the prediction tool reindexes request rows to it).
    """
    if isinstance(payload, tuple) and len(payload) == 2:
        estimator, feature_names = payload
    elif isinstance(payload, dict) and "model" in payload:
        estimator = payload["model"]
        feature_names = payload.get("feature_names")
    else:
        raise PublishError(
            f"unrecognized artifact envelope {type(payload).__name__!r}: "
            "expected a (model, feature_names) tuple or a dict with a 'model' key"
        )
    if not hasattr(estimator, "predict") or not hasattr(estimator, "predict_proba"):
        raise PublishError(
            f"artifact payload does not carry an estimator with predict/predict_proba "
            f"(got {type(estimator).__name__!r})"
        )
    if not isinstance(feature_names, list) or not feature_names:
        raise PublishError("artifact payload carries no usable feature_names list")
    return estimator, feature_names


def write_artifacts(
    estimator: object, feature_names: Sequence[str], staging: Path, name: str
) -> list[Path]:
    """Write the bare estimator, ``model-settings.json`` and ``features.json``.

    Everything lands at the staging root: KServe flattens the storageUri
    prefix into ``/mnt/models``, so ``model-settings.json`` must sit next to
    the artifact with a relative ``uri``.
    """
    import joblib

    staging.mkdir(parents=True, exist_ok=True)
    artifact = staging / f"{name}.joblib"
    joblib.dump(estimator, artifact)
    settings = {
        "name": name,
        "implementation": MODEL_SETTINGS_IMPLEMENTATION,
        "parameters": {"uri": f"./{name}.joblib"},
    }
    settings_path = staging / "model-settings.json"
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    features_path = staging / "features.json"
    features_path.write_text(json.dumps(list(feature_names), indent=2) + "\n", encoding="utf-8")
    LOGGER.info("staged %s", [p.name for p in (artifact, settings_path, features_path)])
    return [artifact, settings_path, features_path]


def make_client() -> object:
    """Build the boto3 S3 client from the Job environment (path-style)."""
    import boto3
    from botocore.config import Config

    endpoint = os.environ.get("AWS_ENDPOINT_URL")
    if not endpoint:
        raise PublishError("AWS_ENDPOINT_URL is not set (in-cluster S4 endpoint required)")
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        config=Config(
            s3={"addressing_style": "path"},
            connect_timeout=5,
            read_timeout=10,
            retries={"max_attempts": 5, "mode": "standard"},
        ),
    )


def wait_for_storage(client: object, attempts: int = STORAGE_WAIT_ATTEMPTS) -> None:
    """Block until the storage service answers ``list_buckets`` or give up."""
    for attempt in range(1, attempts + 1):
        try:
            client.list_buckets()
            LOGGER.info("storage is reachable (attempt %d)", attempt)
            return
        except Exception as error:  # any boto/network error here means "keep waiting"
            if attempt == attempts:
                raise PublishError(f"storage not reachable after {attempts} attempts") from error
            time.sleep(STORAGE_WAIT_DELAY_SECONDS)


def ensure_bucket(client: object, bucket: str) -> None:
    """Create the artifact bucket when it does not exist yet (head 404)."""
    import botocore.exceptions

    try:
        client.head_bucket(Bucket=bucket)
        LOGGER.info("bucket %r exists", bucket)
    except botocore.exceptions.ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code not in ("404", "NoSuchBucket"):
            raise
        LOGGER.info("creating bucket %r", bucket)
        client.create_bucket(Bucket=bucket)


def publish_files(client: object, files: Iterable[Path], bucket: str, prefix: str) -> list[str]:
    """Upload every staged file under ``<prefix>/<name>`` and verify the bytes.

    Each object is read back and byte-compared against the local file; any
    mismatch or an empty file set fails the step. Returns the uploaded keys.
    """
    uploaded: list[str] = []
    for path in files:
        key = f"{prefix}/{path.name}"
        payload = path.read_bytes()
        client.put_object(Bucket=bucket, Key=key, Body=payload)
        read_back = client.get_object(Bucket=bucket, Key=key)["Body"].read()
        if read_back != payload:
            raise PublishError(f"byte verification failed for s3://{bucket}/{key}")
        uploaded.append(key)
        LOGGER.info("uploaded+verified s3://%s/%s (%d bytes)", bucket, key, len(payload))
    if not uploaded:
        raise PublishError("no files to publish (empty artifact set)")
    return uploaded


def main(argv: Sequence[str] | None = None) -> int:
    """Run the publish step; returns a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model-input", required=True, type=Path, help="trained artifact pickle")
    parser.add_argument("--name", default=MODEL_NAME, help="served model name (V2 route)")
    parser.add_argument("--bucket", default="models", help="S4 bucket")
    parser.add_argument("--prefix", default=MODEL_NAME, help="S4 prefix inside the bucket")
    parser.add_argument("--staging", type=Path, help="staging directory (default: <prefix>)")
    args = parser.parse_args(argv)

    import joblib

    payload = joblib.load(args.model_input)
    estimator, feature_names = unwrap_payload(payload)
    staging = args.staging or Path(args.prefix)
    files = write_artifacts(estimator, feature_names, staging, args.name)
    client = make_client()
    wait_for_storage(client)
    ensure_bucket(client, args.bucket)
    publish_files(client, files, args.bucket, args.prefix)
    LOGGER.info("publish complete: s3://%s/%s", args.bucket, args.prefix)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PublishError as error:
        LOGGER.error("publish failed: %s", error)
        sys.exit(1)
