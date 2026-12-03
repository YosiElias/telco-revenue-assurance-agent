# Story Test Plan — TELCO-7

- **Source:** [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) `components.*-model-serving`, `integration_patterns.security_boundaries`, and `testing_strategy.helm_validation`
- **Story:** [TELCO-7](01-context.md) — Provision AWS-compatible model artifact storage
- **Test cases:** 7

## TC-NFR1-09: Optional dependency and external-S3 compatibility

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-1) | IC-10 | high | automated |

Test level — Helm render and configuration contract.

### Preconditions

- Use the parent chart with `aws-compatible-storage.enabled` set to `false`.
- Have a valid external S3-compatible endpoint, bucket, credentials Secret, and model URIs.

### Steps

1. Render the chart with the optional dependency disabled.
2. Confirm the `aws-compatible-storage` resources are absent.
3. Confirm the three model URIs and Secret references still use the external provider.
4. Render the chart again with `aws-compatible-storage.enabled=true`.
5. Confirm the optional subchart is present only in the enabled render.

### Expected Results

- The chart renders successfully in both modes.
- External S3 remains supported when the optional dependency is disabled.
- The optional dependency is installed only when its condition is enabled.

## TC-NFR1-10: Service endpoint and credential contract

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-2) | IC-10 | high | automated |

Test level — Helm render and runtime Secret inspection.

### Preconditions

- Enable `aws-compatible-storage`.
- Use the documented stable `fullnameOverride`.

### Steps

1. Inspect the rendered Service and Secret names.
2. Verify the in-cluster endpoint is `http://telco-model-storage:7480`.
3. Verify the credentials Secret is `telco-model-storage-credentials`.
4. Confirm the Secret keys are exactly `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`.
5. Confirm the region is sourced from `s3.region`.

### Expected Results

- The Service DNS is stable and predictable.
- The credential Secret name and keys match the documented consumer contract.
- No credential value is rendered into Helm output.

## TC-NFR2-04: Artifact manifest and bucket bootstrap

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-2 (AC-3) | IC-10 | high | automated |

Test level — Configuration validation and deployment smoke.

### Preconditions

- Provide the three existing model artifacts from the verified release source.
- Record each artifact’s version and SHA-256 checksum.

### Steps

1. Validate the artifact manifest entries for churn, fraud, and QoE.
2. Deploy with `aws-compatible-storage.enabled=true`.
3. Verify the `telco-models` bucket exists.
4. Verify the three stable object keys exist.
5. Compare each uploaded object’s checksum against the manifest.

### Expected Results

- The bucket is created.
- The three object keys exist.
- No artifact is invented, regenerated, or substituted.
- Each object matches its declared version and checksum.

## TC-NFR1-11: Artifact upload idempotency

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-4) | IC-10 | high | automated |

Test level — Deployment and upgrade smoke.

### Preconditions

- Successfully complete `TC-NFR2-04`.

### Steps

1. Re-run the bucket bootstrap and artifact upload.
2. Inspect the object list and checksums.
3. Change one source checksum without changing its destination key.
4. Re-run the upload.

### Expected Results

- Re-running the upload does not create duplicate objects.
- Existing matching objects are not unexpectedly overwritten.
- A checksum or source mismatch fails clearly instead of silently replacing the destination object.

## TC-NFR1-12: KServe model download and credential safety

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-5) | IC-3, IC-4, IC-5, IC-10 | high | automated |

Test level — Helm render and OpenShift smoke.

### Preconditions

- Enable in-cluster S3 storage and deploy all three InferenceServices.
- Use the reconciled `telco-model-storage` KServe storage-spec Secret.

### Steps

1. Verify each InferenceService references the configured S3 endpoint and the shared `telco-model-storage` Secret.
2. Confirm the shared Secret is compatible with the KServe storage-spec contract.
3. Trigger a model download for churn, fraud, and QoE.
4. Inspect rendered manifests and logs for credential values.

### Expected Results

- KServe successfully downloads each artifact through the configured endpoint.
- The churn, fraud, and QoE services use the expected object keys.
- Credential values are not committed and do not appear in rendered Helm output or logs.

## TC-NFR1-13: Model-to-S3 network policy

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-6) | IC-10 | high | automated |

Test level — Helm render and OpenShift connectivity.

### Preconditions

- Enable in-cluster S3 storage.
- Deploy the churn, fraud, and QoE model pods.

### Steps

1. Inspect each model’s NetworkPolicy.
2. Verify DNS egress is allowed.
3. Verify egress to the in-cluster S3 Service on port `7480` is allowed.
4. Confirm no unnecessary broad CIDR is required when in-cluster storage is enabled.
5. Exercise connectivity from each model pod to the S3 Service.

### Expected Results

- Each model pod can resolve and reach the in-cluster S3 Service.
- Network policies are scoped to the required Service and DNS traffic.
- External-S3 CIDR configuration remains available when in-cluster storage is disabled.

## TC-NFR1-14: Cluster-internal S3 boundary

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-7) | IC-10 | medium | automated |

Test level — Helm render and configuration inspection.

### Preconditions

- Use the default in-cluster storage configuration.

### Steps

1. Inspect the rendered `aws-compatible-storage` values.
2. Verify `route.s3Api` is disabled.
3. Verify `ingress.s3Api` is disabled.
4. Confirm no public S3 Route or Ingress is created.

### Expected Results

- The S3 API is reachable only inside the cluster by default.
- No public S3 exposure is created unless explicitly configured and separately justified.
