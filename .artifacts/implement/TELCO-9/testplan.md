# Story Test Plan — TELCO-9

- **Source:** Local deployment gap plus [TELCO-7](01-context.md) model-storage contract and the three model-contract documents
- **Story:** [TELCO-9](01-context.md) — Train and serve the three ML models
- **Test cases:** 8

## TC-GAP9-01: Pinned dataset ingestion

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| GAP-9 (AC-1) | Model-training dataset input | high | automated |

Test level — Unit and integration.

### Preconditions

- Use the existing pinned dataset definitions.
- Permit network access to Hugging Face only for the local or cluster test.

### Steps

1. Resolve each dataset by repository ID, revision, and filename.
2. Download the churn, RAFM, and Starlink files.
3. Run schema and required-column validation.
4. Run preprocessing on fixture or downloaded data.

### Expected Results

- Each dataset resolves to the documented immutable revision.
- Required labels and feature columns are present.
- Preprocessing is deterministic and records the exact feature order.
- No manually supplied model binary is required.

## TC-GAP9-02: Deterministic preprocessing and split

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| GAP-9 (AC-1, AC-8) | Training data contract | high | automated |

Test level — Unit.

### Preconditions

- Use fixed input fixtures and random seeds.

### Steps

1. Run preprocessing twice with identical input.
2. Compare feature names, encoded values, labels, and split membership.
3. Change one categorical value and confirm the corresponding encoded feature changes.
4. Change the model version and confirm training provenance changes.

### Expected Results

- Repeated runs produce identical training matrices and split assignment.
- Feature order is explicit and stable.
- Preprocessing changes are reflected in the artifact metadata.

## TC-GAP9-03: Three model training and evaluation

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| GAP-9 (AC-2) | Model-training workflow | high | automated |

Test level — Integration with small fixtures.

### Preconditions

- Supply reduced deterministic datasets for fast tests.
- Configure the same algorithms and seeds as the production profile.

### Steps

1. Run the churn LightGBM training path.
2. Run the fraud BalancedRandomForest training path.
3. Run the QoE Starlink Transformer training path.
4. Capture metrics and validation predictions for each model.
5. Force one training failure and confirm no publication step runs.

### Expected Results

- All three models train successfully on the fixture profile.
- Metrics and validation evidence are emitted.
- A training or validation failure blocks artifact publication.

## TC-GAP9-04: Artifact-format and serving-contract reconciliation

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| GAP-9 (AC-3, AC-8) | Model artifact and KServe contract | high | automated |

Test level — Unit, integration, and Helm render.

### Preconditions

- Define the selected format and destination key for each model.
- Update chart values, serving manifests, docs, and tests consistently.

### Steps

1. Export each trained model to its declared serving format.
2. Load the exported artifact with the selected runtime.
3. Run the documented golden prediction for each model.
4. Compare tensor input name, datatype, shape, feature order, output mapping, and score bounds.
5. Render the chart in training and release-artifact modes.

### Expected Results

- Every exported artifact matches the declared runtime and object key.
- Golden predictions satisfy the model contracts.
- No source-project ONNX artifact is silently served as a chart-declared joblib artifact.
- Both modes render with coherent model metadata.

## TC-GAP9-05: Project-owned storage publication

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| GAP-9 (AC-4) | Training-to-S3 publication | high | automated |

Test level — Integration and Helm render.

### Preconditions

- Enable in-cluster AWS-compatible storage.
- Use the chart-managed namespace and `telco-model-storage` Secret.

### Steps

1. Run artifact publication from the training workflow.
2. Inspect the S3 endpoint, bucket, and object keys.
3. Verify the workflow references the project-owned storage Secret.
4. Inspect rendered output and logs for credential values.
5. Attempt to configure an external bucket and confirm the documented training profile rejects it.

### Expected Results

- Artifacts are written only to the project-owned S3 service in the deployed namespace.
- No credential value is committed or rendered.
- The training profile does not use an S3 provider outside the namespace.

## TC-GAP9-06: Artifact provenance and immutability

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| GAP-9 (AC-5) | Model artifact manifest | high | automated |

Test level — Integration.

### Preconditions

- Successfully publish one artifact set.

### Steps

1. Read provenance for dataset revision, model configuration, model version, feature order, and SHA-256.
2. Republish the same artifact set.
3. Change the source revision or model version without changing the destination key.
4. Attempt republishing under the same key.

### Expected Results

- Identical inputs can be verified without duplicate objects.
- A provenance, version, or checksum mismatch fails clearly.
- An existing artifact is never silently replaced with a different model.

## TC-GAP9-07: Helm training and release modes

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| GAP-9 (AC-6, AC-8) | Helm model lifecycle | high | automated |

Test level — Helm render and deployment smoke.

### Preconditions

- Render both release-artifact and training profiles.
- Have a cluster environment with in-cluster storage for the smoke test.

### Steps

1. Render with training disabled and verify release-artifact bootstrap remains unchanged.
2. Render with training enabled and verify all required training resources appear.
3. Verify model InferenceServices do not report ready before artifacts exist.
4. Deploy the training profile and wait for artifact publication.
5. Confirm all three model services become ready.

### Expected Results

- Existing pretrained-artifact deployments remain supported.
- Training mode creates or verifies all three objects before serving.
- Missing artifacts, checksum mismatches, or incomplete training cause deployment failure.
- All three KServe services eventually report ready.

## TC-GAP9-08: End-to-end prediction compatibility

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| GAP-9 (AC-7, AC-8) | Prediction tools to newly trained models | high | automated |

Test level — OpenShift end-to-end smoke.

### Preconditions

- Deploy the training profile successfully.
- Seed the synthetic customer data.
- Use the existing prediction-tool configuration and model version.

### Steps

1. Call churn prediction for a known customer.
2. Call fraud prediction for a known transaction.
3. Call QoE prediction for a known customer location.
4. Trigger dashboard scoring and one analyst chat flow.
5. Change one model version and repeat a prediction.

### Expected Results

- Each prediction returns a valid domain result from the newly trained model.
- Dashboard and chat flows continue to work without prediction API changes.
- Cache entries are invalidated when model identity or version changes.
- The end-to-end checks produce runtime evidence for all three models.
