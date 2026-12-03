# Story Context — TELCO-2

## Story Summary

- **Title:** Predict churn from the latest billing cycle
- **Type:** [DEV]
- **Jira:** N/A. `TELCO-2` is the local story identifier.
- **Epic:** Telco revenue assurance
- **Feature:** Telco Revenue Assurance Agent v1

### User Story

As a revenue assurance analyst, I want a customer's current churn classification so that I can investigate retention risk using the trained LightGBM model.

### Acceptance Criteria

1. **AC-1** Given customer IDs, `predict_churn` uses `fetch_customer_data` and scores the latest `BillingCycleStart` for each customer with the existing LightGBM artifact. It returns a domain churn label associated with each scored customer.
2. **AC-2** Shared prediction tooling converts typed domain fields to the configured serving contract and returns domain results. The caller's ID-based input and result shape remain stable when implementation changes serving runtime.
3. **AC-3** Repeating an equivalent successful prediction reuses its cached result. Changing the relevant data or model invalidates the old result, and failures remain retryable.
4. **AC-4** The chart renders the churn KServe InferenceService and its selected runtime/configuration, using a stable configured endpoint, model artifact reference, service account authentication, and scoped network access. The chosen runtime and preprocessing are backed by evidence using the existing artifact.

### Implementation Guidance

- Source the original Churn Prediction experiment artifact and record its provenance and preprocessor. An HTTP stub can prove the adapter's contract and the actual saved artifact should drive the runtime compatibility and golden prediction checks.
- Use an observable cache contract for repeats and invalidation. Choose a bounded key/TTL that accounts for model and feature identity during `/plan`.
- Select only the runtime justified by the artifact. Carry the KServe v2 boundary and scoped credentials from the diagram into the chart. Keep storage URI and endpoints configuration-driven.

### Testing Approach

Use the [story test plan](testplan.md) to map all 5 cases to implementation tasks. Exercise public behavior and relevant service boundaries with fixtures before full deployment.

| Acceptance criterion | Test cases |
| --- | --- |
| AC-1 | `TC-FR2-01` |
| AC-2 | `TC-FR2-02` |
| AC-3 | `TC-FR2-03` |
| AC-4 | `TC-NFR1-02`, `TC-NFR2-01` |

### Dependencies

| Story | Status | Merged | Risk |
| --- | --- | --- | --- |
| [TELCO-1](../TELCO-1/01-context.md) | Pending at architecture snapshot | No | Seed and query the synthetic telco store. Verify this dependency on the chosen base before planning. |

## Design Context

### Relevant Design Sections

- **components.churn-model-serving** Reuse the pre-trained LightGBM artifact. Assess native KServe serving against a compatible wrapper with the real artifact, including feature order and preprocessing, then document the tested selection. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L152–176.
- **components.prediction-tools** Introduce the shared cached Python prediction boundary. Customer IDs lead to data-fetch and model features inside the tool. Keep the service and protocol behind the domain result. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L227–251.
- **integration_patterns.protocols + security_boundaries** The architecture intends authenticated KServe v2 inference with scoped network access and Secret references where the artifact URI requires them. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L298–327.
- **Topology** [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd) L11, L12, L13.

```mermaid
flowchart TB
  PredTools -->|Customer IDs| DataFetch
  DataFetch -->|SQL 🔒| DB
  PredTools -->|KServe v2 🔒| ChurnModel[KServe: Churn Model]
```

Open the design spans and the relevant diagram span. Read the cited PRD and KB excerpts as needed to lock interfaces. Start with `architectures/mcp-tool-integration.md`, `architectures/model-serving-gateway.md`, `deployment/helm-kserve-runtime-deployer-job-inline-rbac.md` for implementation patterns. Keep the stock `/plan` citation-read budget.

#### Knowledge-base references

The excerpts below record the design's selected patterns and how Telco will exercise them. The peer paths come from the referenced local KB snapshots. Resolve the source revision when going beyond an excerpt.

- **prediction-tools** Design match — Tool integration patterns for caching implementation addressing deployment question 1. Reuse result caching and explicit error handling at the call boundary. Apply it inside the direct Python SDK tool path selected by the design. KB example — ansible-log-analysis `src/alm/tools/loki_tools.py` L127–137. Verify with `TC-FR2-03`. [architectures/mcp-tool-integration.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/mcp-tool-integration.md) L327–373. [ansible-log-analysis](https://github.com/rh-ai-quickstart/ansible-log-analysis)
- **churn-model-serving** Design match — Model serving patterns for KServe with native runtime assessment. Reuse a distinct named KServe InferenceService and the typed inference request/response adapter. Derive Telco tensor schemas from the actual artifact. KB example — portfolio-manager-agent `deploy/helm/templates/inferenceservice-guidelines-mlp.yaml` and `tools/guidelines/src/app.py` L556–576. Verify with `TC-FR2-02`, `TC-NFR1-02`. [architectures/model-serving-gateway.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/model-serving-gateway.md) L337–433. [portfolio-manager-agent](https://github.com/rh-ai-quickstart/portfolio-manager-agent)
- **churn-model-serving** Design match — Runtime switching strategies for KServe deployment. Reuse explicit runtime, image, service account, and model URI selection. Keep resource names stable and permissions scoped to the chosen runtime path. KB example — multimodal-compliance-monitor `deploy/helm/ppe-compliance-monitor/templates/runtime-deployer.yaml` and `app/runtime/create_runtime.py`. Verify with `TC-NFR1-02`. [deployment/helm-kserve-runtime-deployer-job-inline-rbac.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/helm-kserve-runtime-deployer-job-inline-rbac.md) L28–57, L96–125. [multimodal-compliance-monitor](https://github.com/rh-ai-quickstart/multimodal-compliance-monitor)
- **churn-model-serving** Design match — Artifact format handling for MLServer sklearn runtime. Use a deterministic build-time extraction pattern if the actual artifact is wrapped. Verify that the extracted artifact and preprocessing reproduce the original prediction before choosing a native runtime. KB example — portfolio-manager-agent `tools/guidelines-model/Dockerfile` and `tools/guidelines-model/unwrap_model.py`. Verify with `TC-NFR2-01`. [deployment/container-build-mlserver-model-unwrap-multistage.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/container-build-mlserver-model-unwrap-multistage.md) L28–100. [portfolio-manager-agent](https://github.com/rh-ai-quickstart/portfolio-manager-agent)

### PRD Requirements Covered

- **FR-2** Return per-customer churn predictions from the latest billing cycle using the existing churn model. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L64–86.
- **NFR-1** Ship a unified OpenShift AI Helm deployment with configurable model endpoints, on-cluster LLM and remote fallback. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–97.
- **NFR-2** Use the existing trained artifacts and keep serving protocol and preprocessing behind the prediction tools. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–88.

### Story Test Plan

[testplan.md](testplan.md) defines 5 test cases. IDs `TC-FR2-01`, `TC-FR2-02`, `TC-FR2-03`, `TC-NFR1-02`, `TC-NFR2-01`.

## Codebase Context

### Affected Components

#### Telco quickstart scaffold

- **Location:** `chart/`, with [Chart.yaml](../../../chart/Chart.yaml), [values.yaml](../../../chart/values.yaml), and the existing model access test template.
- **Current patterns:** The architecture snapshot has a template chart and no app packages, CI configuration, or project test harness.
- **What changes:** Add the shared Python prediction package and churn adapter. Add churn-specific serving resources to `chart/` and reuse TELCO-1's workspace, data fetch, and checks.
- **Existing tests:** Chart lint and render were run against the scaffold. Update the cited package paths, signatures, and checks from the approved prerequisite commits before planning.

### Cited, not opened

| Path | Why |
| --- | --- |
| [Story index](../story-index.md) | Dependency order, source fingerprints, and coverage matrix. |

### Relevant Types and Interfaces

- **IC-2** Structured `fetch_customer_data` and database queries using customer IDs and optional fields.
- **IC-3** `predict_churn` to the churn inference service.
- **IC-10** Rendered Helm deployment and its OpenShift Route, Service, secret, and workload connections.

### Relevant APIs

`predict_churn(customer_ids)` returns churn labels attached to customer IDs. Exact tensor names, ordering, dtypes, original preprocessor, and output-label mapping must come from the original experiment or verified artifact probes.

## Repository Topology

- **Origin:** `rh-ai-quickstart/telco-revenue-assurance-agent`
- **Type:** Direct based on the configured Git origin. The GitHub `isFork` field was unavailable during handoff.
- **Default PR target:** `main`, confirmed from `origin/HEAD`.
- **Local base:** A branch containing the validated prerequisite commits with a resolvable `origin/<base>` ref for the stock Git checks. Confirm the actual base when invoking this story.

## Validation Profile

### Commit Format

- **Pattern:** `feat: <description>` for new behavior, `test: <description>` for the QE tests.
- **Discovered from:** Conventional commit messages on the Telco branch. The test-only story uses the corresponding conventional type.

### Pre-PR Checks (ordered)

These are the intended workspace commands supplied by the preceding stories. Verify actual commands and required inputs on the selected base.

1. `make setup` — install the workspace dependencies from the lockfiles after the bootstrap task. Use the affected package install when working on a later story.
2. `make lint` — run existing lint and formatting checks for the applicable workspaces.
3. `make test` — run workspace unit and contract suites. Use the affected pytest or frontend test file for task feedback.
4. `make test-integration` — exercise the relevant boundaries with a disposable database and test service endpoints. Document required inputs in the repo.
5. `make helm-depend` — build from the locked chart dependencies.
6. `make helm-lint` — lint the chart.
7. `make helm-template` — render the chart and run the story's manifest assertions.

### PR Conventions

- **Title format:** Describe the scoped change in the repository's conventional style.
- **PR template:** Default. The architecture snapshot has no custom template.
- **Description guidance:** Record verified acceptance criteria, local checks, and any live checks still pending.

### Coverage Tooling

- **Command:** Establish Python coverage with pytest-cov in TELCO-1. Use the workspace's frontend coverage command once TELCO-5 introduces React tests.
- **Report location:** Use the chosen runner's generated coverage report for each changed package.
- **View command:** Review the runner summary and line or branch details for new public behavior.
- **Minimum new-code coverage:** 90% default from `implement` unless the project defines its own threshold.

### Discovered from

- The existing Telco Git history, scaffold chart, architecture testing strategy, and the Factory workspace bootstrapping and deployment conventions.

## Open Questions

- **Inbound contract:** IDs are fixed for the public tool. Verify the Churn Prediction experiment's stored artifact, feature order, dtype, and output mapping before locking the serving contract.
- **Story boundary:** Churn and shared prediction infrastructure. Fraud and QoE add adapters in their own stories.
- **Spec vs AC:** Architecture fixes the public ID input and models' KServe v2 wiring. Runtime selection, including a compatible wrapper where needed, is deferred by the design.
- **Missing knob:** Determine safe batch size, timeout, and bounded cache invalidation from the runtime contract and deployment settings.
- **Placement:** Reuse the TELCO-1 data fetch and add the shared prediction package.
- **Runtime dependency:** Locate the real LightGBM artifact and verify image/runtime and preprocessor compatibility.
- **Shared-state predicate:** Cache successful values with model and feature identity and keep failure paths retryable.
