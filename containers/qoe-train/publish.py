"""Post-training publish step for the Starlink QoE artifact trio.

Runs inside the QoE training Job after ``jupyter nbconvert --execute`` has
trained ``starlink_model.ipynb``: it uploads the freshly written artifact trio
(``starlink_transformer.pth``, ``scaler.joblib``, ``label_encoders.joblib``)
to ``s3://<bucket>/<prefix>`` with path-style addressing, a bounded
storage-health wait, bucket creation on 404, and byte-for-byte read-back
verification. No unwrap or ``model-settings.json`` here — the QoE predictor
is the experiment's Flask app in a custom ServingRuntime, not MLServer.

The trio must arrive together: the state_dict only loads against the exact
``StarlinkTransformer`` definition and the scaler/label encoders must match
training exactly, so a partial upload fails the Job instead of serving a
mismatched set.

Credentials and the endpoint arrive as environment variables
(``AWS_ENDPOINT_URL``, ``AWS_ACCESS_KEY_ID``, ``AWS_SECRET_ACCESS_KEY``,
``AWS_DEFAULT_REGION``); nothing here is cluster-aware.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from collections.abc import Iterable
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
LOGGER = logging.getLogger("qoe-publish")

#: Storage liveness wait: bounded, matching the pinned upload mechanics
#: (90 attempts x 2s) so a slow RGW start does not fail the Job instantly.
STORAGE_WAIT_ATTEMPTS = 90
STORAGE_WAIT_DELAY_SECONDS = 2.0

#: The artifact trio the training notebook writes under ``models/``.
ARTIFACT_NAMES = ("starlink_transformer.pth", "scaler.joblib", "label_encoders.joblib")


class PublishError(RuntimeError):
    """A publish step failure; the Job exits non-zero when this escapes."""


def collect_artifacts(models_dir: Path) -> list[Path]:
    """Return the trio from the training output directory (all three required)."""
    files = [models_dir / name for name in ARTIFACT_NAMES]
    missing = [str(path) for path in files if not path.is_file()]
    if missing:
        raise PublishError(f"training artifacts missing: {', '.join(missing)}")
    return files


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
    """Upload every artifact under ``<prefix>/<name>`` and verify the bytes.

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


def main(argv: list[str] | None = None) -> int:
    """Run the publish step; returns a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--models-dir", type=Path, default=Path("models"), help="training output directory"
    )
    parser.add_argument("--bucket", default="models", help="S4 bucket")
    parser.add_argument("--prefix", default="qoe", help="S4 prefix inside the bucket")
    args = parser.parse_args(argv)

    files = collect_artifacts(args.models_dir)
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
