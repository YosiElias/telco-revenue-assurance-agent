# Story Context — TELCO-9

## Story Summary

- **Title:** Train and serve the three ML models
- **Type:** [DEV]
- **Jira:** N/A. `TELCO-9` is the local post-v1 gap story.
- **Epic:** Telco revenue assurance
- **Feature:** Self-contained model training and serving

### User Story

As a deployment operator, I want the quickstart to train the churn, fraud, and QoE models from the pinned Hugging Face datasets, publish the resulting artifacts to project-owned in-cluster storage, and serve them through the existing KServe integration so that a deployment does not require unavailable pretrained binaries.

### Gap Analysis

The current project expects ready model artifacts:

- The v1 architecture explicitly excludes retraining for all three models and starts from existing churn, RAFM, and Starlink artifacts. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L152–214.
- `modelStorage.bootstrap.artifacts` expects immutable release URLs, destination keys, versions, and SHA-256 checksums. Every current source and checksum is empty. [chart/values.yaml](../../../chart/values.yaml) L51–77.
- The storage bootstrap downloads and verifies release artifacts; it does not generate them. The current checkout intentionally contains no trained binaries. [docs/model-storage.md](../../../docs/model-storage.md) L17–47.
- The prediction tools already define stable caller-facing feature order, preprocessing, KServe V2 tensor, and output contracts for the three models. The model docs are the compatibility boundary that new training output must satisfy. [docs/churn-model.md](../../../docs/churn-model.md), [docs/fraud-model.md](../../../docs/fraud-model.md), and [docs/qoe-model.md](../../../docs/qoe-model.md).

The local source project supplies the missing training logic:

- Its churn pipeline preprocesses the synthetic customer dataset, trains LightGBM, evaluates it, exports a native LightGBM artifact, and uploads it to S3. [03-telco-churn-kfp-pipeline.py](../../../../../../gitlab-telco/telco-revenue-assurance-agent/pipeline/03-telco-churn-kfp-pipeline.py) L20–308.
- Its RAFM pipeline preprocesses the revenue-assurance dataset, trains a BalancedRandomForest, evaluates and validates it, exports ONNX, and uploads it to S3. [01-telco-revass-randomforest-pipeline.py](../../../../../../gitlab-telco/telco-revenue-assurance-agent/pipeline/01-telco-revass-randomforest-pipeline.py) L20–308.
- Its Starlink pipeline preprocesses satellite QoE data, trains and validates a Transformer, exports ONNX, and uploads the model plus preprocessing artifacts to S3. [starlink_qoe_pipeline.py](../../../../../../gitlab-telco/telco-revenue-assurance-agent/pipeline/starlink_qoe_pipeline.py) L40–453.
- Its standalone serving manifests are useful references, but they hardcode foreign namespaces, storage Secrets, and object paths. They must be reconciled with this project's chart rather than copied as-is. The source manifests use `showcase` or `starlink` namespaces and `my-data-connection`/`starlink-data-connection`; the quickstart uses `telco-model-storage` and chart-managed InferenceServices. [churn-inferenceservice.yaml](../../../../../../gitlab-telco/telco-revenue-assurance-agent/serving/churn-inferenceservice.yaml) L28–55, [rafm-inferenceservice.yaml](../../../../../../gitlab-telco/telco-revenue-assurance-agent/serving/rafm-inferenceservice.yaml) L30–57, and [starlink-qoe-inferenceservice.yaml](../../../../../../gitlab-telco/telco-revenue-assurance-agent/serving/starlink-qoe-inferenceservice.yaml) L4–45.

The implementation gap is therefore not only adding training code. It is defining a reproducible training-to-serving path that produces artifacts compatible with the current prediction contracts, writes them only to the project-owned in-cluster S3 service, and makes KServe wait for the exact verified artifacts before serving.

### Acceptance Criteria

1. **AC-1** The project provides one reproducible training workflow for all three models. It uses the already-pinned Hugging Face datasets and revisions, performs deterministic preprocessing and train/test splits, records feature order and model metadata, and does not require manually supplied model binaries.
2. **AC-2** The workflow trains the three models using the algorithms ported from the local source project: LightGBM churn, BalancedRandomForest fraud, and Starlink Transformer QoE. Each run emits evaluation metrics and a validation prediction, and failures block artifact publication.
3. **AC-3** Artifact output and serving are reconciled into one explicit contract. The implementation either preserves the chart's current formats and keys, or changes the chart, runtime, URI, model version, documentation, and tests together. It must not leave ONNX outputs from the source project pointing at the current `sklearn-model.joblib`/`starlink-model.joblib` expectations accidentally.
4. **AC-4** Training artifacts are published only to the project-owned in-cluster S3 service in the release namespace, using the existing `telco-model-storage` credentials and Secret contract. The workflow uses no S3 bucket outside the deployed namespace and renders no credential values.
5. **AC-5** Artifact publication is deterministic and immutable for a given dataset revision, model configuration, and model version. It records provenance, source revision, feature order, SHA-256 checksum, and model version, and refuses to overwrite a different artifact under the same destination key.
6. **AC-6** The chart provides a training mode that creates or updates all required model objects before the three InferenceServices become ready. Existing release-artifact mode remains supported when pretrained sources are available, so the new path does not remove the current deployment contract.
7. **AC-7** After training, the existing churn, fraud, and QoE prediction tools successfully call all three served models through their documented KServe V2 contracts. Model IDs, versions, feature order, categorical encoding, output mapping, and score bounds remain consistent between training, serving, prediction tools, and cache invalidation.
8. **AC-8** Helm rendering, local tests, model-contract tests, and deployment checks cover both training and release-artifact modes. Documentation explains the new prerequisites, Hugging Face dataset access, execution order, artifact provenance, and rollback behavior.

### Implementation Guidance

- Port reusable KFP component logic from the local source project into the quickstart's own package and container build. Do not retain runtime dependencies on the external `gitlab-telco` checkout.
- Reuse the pinned dataset definitions and Hugging Face loader already present in `packages/data-store`; do not duplicate repository IDs, revisions, or filenames.
- Keep training as an explicit profile or value, such as `modelTraining.enabled`, rather than silently training on every Helm upgrade. Preserve `modelStorage.bootstrap` as the release-artifact path.
- Decide the artifact format matrix during planning:
  - churn: native LightGBM `model.txt` is preferred if it satisfies the existing contract;
  - fraud: either keep a scikit-learn joblib artifact or adopt ONNX, but update the serving runtime, URI, and tests consistently;
  - QoE: if ONNX is retained from the source pipeline, publish the scaler and label encoders with it and define how they are loaded at serving time.
- Move all hardcoded source-project values into chart values: KFP endpoint, base image, namespace, Secret names, bucket, object keys, resource limits, and S3 endpoint.
- Ensure training has network access only to the pinned Hugging Face dataset source, cluster DNS, and project-owned S3 Service. Do not use an unrelated external S3 provider.
- Add provenance metadata without changing the prediction API. Cache keys must continue to include the model ID and version so a newly trained model version invalidates prior predictions.
- Validate a golden prediction for each model before upload. Verify the exact feature order and mappings against `docs/churn-model.md`, `docs/fraud-model.md`, and `docs/qoe-model.md`.
- Make the deployment fail closed if training succeeds but an artifact is missing, if a checksum does not match, or if serving readiness precedes artifact publication.
- Update the architecture or add a documented post-v1 amendment because this story intentionally changes the v1 “no retraining” boundary.

### Testing Approach

Use the [story test plan](testplan.md) to map all 8 cases to implementation tasks. Validate dataset and preprocessing logic locally before requiring a cluster pipeline run.

| Acceptance criterion | Test cases |
| --- | --- |
| AC-1 | `TC-GAP9-01`, `TC-GAP9-02` |
| AC-2 | `TC-GAP9-03` |
| AC-3 | `TC-GAP9-04` |
| AC-4 | `TC-GAP9-05` |
| AC-5 | `TC-GAP9-06` |
| AC-6 | `TC-GAP9-07` |
| AC-7 | `TC-GAP9-08` |
| AC-8 | `TC-GAP9-02`, `TC-GAP9-04`, `TC-GAP9-07`, `TC-GAP9-08` |

### Dependencies

| Story | Status | Merged | Risk |
| --- | --- | --- | --- |
| [TELCO-1](../TELCO-1/01-context.md) | Done in local story set | Verify on chosen base | Pinned Hugging Face dataset loading and relational data model. |
| [TELCO-2](../TELCO-2/01-context.md) | Done in local story set | Verify on chosen base | Churn prediction and KServe contract. |
| [TELCO-3](../TELCO-3/01-context.md) | Done in local story set | Verify on chosen base | Fraud prediction and KServe contract. |
| [TELCO-4](../TELCO-4/01-context.md) | Done in local story set | Verify on chosen base | QoE prediction and KServe contract. |
| [TELCO-7](../TELCO-7/01-context.md) | Done in local story set | Verify on chosen base | In-cluster S3, storage Secret, artifact bootstrap, and KServe wiring. |

### Design Context

This is a post-v1 scope change discovered during deployment testing. The original architecture's “existing artifact, no retraining” boundary remains the baseline; this story supersedes it only for the new self-contained training profile. Preserve all caller-facing prediction contracts and the project-owned storage boundary from TELCO-7.

The source material is the local trainer checkout at `/home/yelias/Desktop/Projects/gitlab-telco/telco-revenue-assurance-agent`. Use it to identify algorithms and transformations, then vendor the required code into this quickstart and adapt it to the chart. Do not make the external checkout a deployment prerequisite.
