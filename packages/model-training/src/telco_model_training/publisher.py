from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

from telco_model_training.artifacts import ArtifactResult, canonical_json
from telco_model_training.settings import PublicationSettings


class ArtifactPublicationError(RuntimeError):
    pass


class S3ArtifactPublisher:
    def __init__(self, settings: PublicationSettings):
        self.settings = settings
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.endpoint,
            region_name=settings.region,
            verify=settings.verify_ssl,
        )

    def wait_for_bucket(self) -> None:
        deadline = time.monotonic() + self.settings.wait_seconds
        while True:
            try:
                self.client.head_bucket(Bucket=self.settings.bucket)
                return
            except ClientError as error:
                error_code = error.response.get("Error", {}).get("Code")
                if error_code in {"404", "NoSuchBucket", "NotFound"}:
                    try:
                        self.client.create_bucket(Bucket=self.settings.bucket)
                    except ClientError as create_error:
                        create_code = create_error.response.get("Error", {}).get("Code")
                        if create_code not in {
                            "BucketAlreadyExists",
                            "BucketAlreadyOwnedByYou",
                        }:
                            raise
                    return
                if time.monotonic() >= deadline:
                    raise ArtifactPublicationError(
                        f"project-owned S3 bucket did not become ready: {self.settings.bucket}"
                    ) from error
                time.sleep(5)

    def publish(self, artifact: ArtifactResult) -> str:
        manifest_key = f"{artifact.key}.manifest.json"
        existing_manifest = self._get_json_object(manifest_key)
        existing_metadata = self._head_object(artifact.key)

        if existing_manifest is not None:
            if canonical_json(existing_manifest) != canonical_json(artifact.manifest):
                raise ArtifactPublicationError(
                    f"refusing to overwrite different provenance at s3://{self.settings.bucket}/{manifest_key}"
                )
            if existing_metadata is None:
                raise ArtifactPublicationError(
                    f"manifest exists without its model artifact at s3://{self.settings.bucket}/{artifact.key}"
                )
            self._verify_existing_checksum(artifact, existing_metadata)
            return "verified"

        if existing_metadata is not None:
            raise ArtifactPublicationError(
                f"model artifact exists without provenance at s3://{self.settings.bucket}/{artifact.key}"
            )

        self.client.put_object(
            Bucket=self.settings.bucket,
            Key=artifact.key,
            Body=Path(artifact.path).read_bytes(),
            Metadata={
                "model": artifact.model,
                "model-version": artifact.manifest["model_version"],
                "sha256": artifact.checksum,
            },
        )
        self.client.put_object(
            Bucket=self.settings.bucket,
            Key=manifest_key,
            Body=(canonical_json(artifact.manifest) + "\n").encode("utf-8"),
            ContentType="application/json",
        )
        return "published"

    def _head_object(self, key: str) -> dict[str, Any] | None:
        try:
            return self.client.head_object(Bucket=self.settings.bucket, Key=key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise

    def _get_json_object(self, key: str) -> Mapping[str, Any] | None:
        try:
            response = self.client.get_object(Bucket=self.settings.bucket, Key=key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise
        import json

        return json.loads(response["Body"].read().decode("utf-8"))

    def _verify_existing_checksum(
        self, artifact: ArtifactResult, metadata: dict[str, Any]
    ) -> None:
        stored_checksum = metadata.get("Metadata", {}).get("sha256")
        if stored_checksum == artifact.checksum:
            return
        response = self.client.get_object(Bucket=self.settings.bucket, Key=artifact.key)
        import hashlib

        digest = hashlib.sha256()
        for block in iter(lambda: response["Body"].read(1024 * 1024), b""):
            digest.update(block)
        if digest.hexdigest() != artifact.checksum:
            raise ArtifactPublicationError(
                f"checksum mismatch for existing model at s3://{self.settings.bucket}/{artifact.key}"
            )
