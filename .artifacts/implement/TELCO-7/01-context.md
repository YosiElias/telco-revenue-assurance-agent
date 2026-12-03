flow# Story Context — TELCO-7

## Story Summary

- **Title:** Provision AWS-compatible model artifact storage
- **Type:** [DEV]
- **Jira:** N/A. `TELCO-7` is the local story identifier.
- **Epic:** Telco revenue assurance
- **Feature:** Telco Revenue Assurance Agent v1

### User Story

As a deployment operator, I want optional in-cluster AWS-compatible S3 storage for the three existing model artifacts so that KServe can reliably download them without depending on an external storage service that the prior delivery boundary did not provision.

### Acceptance Criteria

1. **AC-1** The parent chart renders correctly with `aws-compatible-storage.enabled` set to both `true` and `false`. The optional subchart is installed only when enabled, and existing external-S3 deployments continue to work when it is disabled.
2. **AC-2** When in-cluster storage is enabled, the deployment uses a stable `fullnameOverride`, exposes the documented in-cluster endpoint `http://<fullname>:7480`, and creates the documented credentials Secret `<fullname>-credentials` with keys `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. Region is sourced from `s3.region`.
3. **AC-3** The parent chart provisions the `telco-models` bucket and uploads the three existing model artifacts to stable object keys:
   - `churn/lightgbm-model.txt`
   - `fraud/sklearn-model.joblib`
   - `qoe/starlink-model.joblib`

   Artifact sources must be explicitly defined and release-controlled; no model file may be invented, regenerated, or fabricated. Each entry must record its source, destination key, model version, and SHA-256 checksum, or document why a checksum is unavailable before implementation is considered complete.
4. **AC-4** Bucket creation and model upload are idempotent. Re-running deployment or upgrade does not duplicate objects, does not overwrite an unexpected source, and detects a source or checksum mismatch rather than silently replacing a different artifact.
5. **AC-5** The three existing churn, fraud, and QoE InferenceServices reference the configured S3 endpoint and a correctly reconciled KServe storage-spec Secret. KServe can download each artifact through the configured endpoint, and credential values are never committed or rendered into Helm output.
6. **AC-6** Model network policies permit the model pods to reach the in-cluster S3 Service on port `7480` and the DNS required to resolve it, without using an unnecessary broad CIDR fallback.
7. **AC-7** The S3 API remains cluster-internal by default. `route.s3Api` and `ingress.s3Api` are not enabled unless a documented deployment requirement justifies exposing them.

### Implementation Guidance

- Add `aws-compatible-storage` as an optional parent-chart dependency gated by `aws-compatible-storage.enabled`. Use the chart at `https://github.com/rh-ai-quickstart/ai-architecture-charts/tree/main/aws-compatible-storage`.
- Verify and lock a compatible released version of that chart during implementation.
- Use the stable `fullnameOverride: telco-model-storage` so the Service DNS and Secret name remain predictable across releases.
- The expected in-cluster endpoint is `http://telco-model-storage:7480`, and the subchart credentials Secret is `telco-model-storage-credentials`.
- Keep external S3-compatible providers supported when the optional in-cluster dependency is disabled. Do not remove or silently change the existing model-storage URI and Secret configuration contract.
- For external providers, allow the same shared `telco-model-storage` Secret to be precreated with provider-specific endpoint and credential metadata. The chart must not assume the in-cluster endpoint when the optional dependency is disabled.
- Define artifact inputs explicitly. The three artifacts must come from the existing release artifacts already validated by TELCO-2, TELCO-3, and TELCO-4, supplied either by an external S3-compatible source or a release manifest backed by the same verified binaries. The parent chart must not create or substitute model files.
- Record artifact provenance, model version, and SHA-256 for each object. The current chart declares model version `1` for all three models but does not commit artifact checksums; implementation must capture the actual checksums from the release artifacts before merge.
- Keep bucket bootstrap and artifact upload logic in the parent chart, not in the `aws-compatible-storage` subchart.
- Consolidate the three existing per-model storage Secret names into one shared KServe storage-spec Secret named `telco-model-storage`, and update every churn, fraud, and QoE reference consistently.
- Reconcile the `aws-compatible-storage` credentials Secret with the `telco-model-storage` KServe storage-spec Secret contract. Do not assume the subchart Secret is directly usable without adding the endpoint, region, and protocol metadata that the selected KServe version requires.
- Update the model network policies so KServe can reach the in-cluster S3 Service. Prefer a Service-scoped selector over a broad private CIDR. Preserve configurable external CIDRs for external-S3 deployments.
- Keep `route.s3Api` and `ingress.s3Api` disabled by default. If a deployment needs public S3 access, document the reason and the additional authorization boundary separately.
- Ensure repeated deployment is safe. Use object keys that do not depend on run IDs, compare source and destination checksums, and fail rather than overwrite an existing object when the expected checksum does not match.

### Testing Approach

Use the [story test plan](testplan.md) to map all 7 acceptance criteria to implementation tasks. Exercise Helm rendering, Secret wiring, credential safety, bucket and object behavior, KServe download, and network-policy reachability.

| Acceptance criterion | Test cases |
| --- | --- |
| AC-1 | `TC-NFR1-09` |
| AC-2 | `TC-NFR1-10` |
| AC-3 | `TC-NFR2-04` |
| AC-4 | `TC-NFR1-11` |
| AC-5 | `TC-NFR1-12` |
| AC-6 | `TC-NFR1-13` |
| AC-7 | `TC-NFR1-14` |

### Dependencies

| Story | Status | Merged | Risk |
| --- | --- | --- | --- |
| [TELCO-2](../TELCO-2/01-context.md) | Pending at architecture snapshot | No | Predict churn from the latest billing cycle and validate the churn artifact. Verify this dependency on the chosen base before planning. |
| [TELCO-3](../TELCO-3/01-context.md) | Pending at architecture snapshot | No | Predict fraud for each transaction and validate the RAFM artifact. Verify this dependency on the chosen base before planning. |
| [TELCO-4](../TELCO-4/01-context.md) | Pending at architecture snapshot | No | Score quality of experience for customer locations and validate the Starlink artifact. Verify this dependency on the chosen base before planning. |
| [TELCO-5](../TELCO-5/01-context.md) | Pending at architecture snapshot | No | Run scoring and view revenue assurance metrics. Verify this dependency on the chosen base before planning. |

## Design Context

### Relevant Design Sections

- **components.churn-model-serving, components.fraud-model-serving, components.qoe-model-serving** Each model reuses an existing trained artifact and KServe serving. This story supplies the missing storage prerequisite without changing model behavior. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L152–215.
- **integration_patterns.security_boundaries** Model storage credentials are already intended to flow through OpenShift Secrets. This story makes that boundary concrete for both in-cluster and external S3-compatible storage. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L319–327.
- **testing_strategy.helm_validation** The optional dependency, credential references, endpoint wiring, and network policies must be verifiable from rendered manifests. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L332–354.
- **Topology** [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd) L3–16.

### Current Storage Gap

- TELCO-2, TELCO-3, and TELCO-4 already configure model-storage URIs and existing Secret references.
- No story currently provisions S3-compatible storage, creates the model bucket, uploads the three trained artifacts, wires credentials to KServe, or verifies that KServe can download them.
- TELCO-8, the QE story, currently assumes a Factory deployment with valid model artifact access.
- The prior delivery boundary excluded a separate storage service. This story explicitly allows opt-in in-cluster S3-compatible storage while preserving external S3 support.

### PRD Requirements Covered

- **NFR-1** Ship a unified OpenShift AI Helm deployment with configurable model endpoints, on-cluster LLM and remote fallback. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–97.
- **NFR-2** Use the existing trained artifacts and keep serving protocol and preprocessing behind the prediction tools. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–88.
- **NFR-3** Keep demo scale and v1 boundaries, including the full datasets, on-demand runs, and no numeric chat latency target. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–117.

### Story Test Plan

[testplan.md](testplan.md) defines 7 test cases. IDs `TC-NFR1-09` through `TC-NFR1-14` and `TC-NFR2-04` cover optional dependency rendering, endpoint and Secret wiring, credential safety, bucket and object creation, upload idempotency, KServe model download, and network-policy reachability.

## Codebase Context

### Affected Components

- **Parent Helm chart** Add the optional `aws-compatible-storage` dependency, storage values, bucket bootstrap, artifact upload, and network-policy wiring.
- **KServe InferenceServices** Reconcile the churn, fraud, and QoE model-storage Secret and endpoint references.
- **Model network policies** Allow model pods to reach the in-cluster S3 Service while preserving external-S3 configuration.

### Relevant Types and Interfaces

- **In-cluster S3 endpoint:** `http://telco-model-storage:7480`
- **Credentials Secret:** `telco-model-storage-credentials`
- **KServe storage-spec Secret:** `telco-model-storage`
- **Credential keys:** `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`
- **Region source:** `s3.region`
- **Bucket:** `telco-models`
- **Object keys:** `churn/lightgbm-model.txt`, `fraud/sklearn-model.joblib`, `qoe/starlink-model.joblib`

## Repository Topology

- **Origin:** `rh-ai-quickstart/telco-revenue-assurance-agent`
- **Type:** Direct based on the configured Git origin.
- **Default PR target:** `main`
- **Local base:** A branch containing the validated prerequisite commits with a resolvable `origin/<base>` ref. Confirm the actual base when invoking this story.

## Validation Profile

### Commit Format

- **Pattern:** `feat: <description>`
- **Discovered from:** Conventional commit messages on the Telco branch.

### Pre-PR Checks (ordered)

1. `make setup` — install workspace dependencies from the lockfiles.
2. `make lint` — run existing lint and formatting checks.
3. `make test` — run workspace unit and contract suites.
4. `make helm-depend` — build the locked chart dependencies.
5. `make helm-lint` — lint the chart.
6. `make helm-template` — render the chart with the optional dependency enabled and disabled.
7. Run the story-specific manifest, Secret, bucket, artifact, KServe, and network-policy checks.

### Coverage Tooling

- **Command:** Use the workspace coverage runner established by the preceding stories.
- **Report location:** Use the runner’s generated coverage report.
- **Minimum new-code coverage:** 90% default from `implement`, unless the project defines its own threshold.

## Open Questions

- **Artifact source:** Confirm the exact release URI or bundle path for each existing model artifact and capture its SHA-256. Do not proceed with placeholder files.
- **KServe contract:** Verify the exact storage-spec Secret metadata required by the selected KServe release for `telco-model-storage`, including endpoint, region, and TLS/HTTP indicators.
- **Network policy selector:** Confirm the `aws-compatible-storage` Service and pod labels so the model network policies can target the in-cluster S3 Service without a broad CIDR.
