# Story Context — TELCO-3

## Story Summary

- **Title:** Predict fraud for each transaction
- **Type:** [DEV]
- **Jira:** N/A. `TELCO-3` is the local story identifier.
- **Epic:** Telco revenue assurance
- **Feature:** Telco Revenue Assurance Agent v1

### User Story

As a fraud analyst, I want to score the transactions that belong to selected customers so that I can identify transaction-level fraud without mixing it with customer churn.

### Acceptance Criteria

1. **AC-1** `predict_fraud` accepts customer IDs and returns a domain `Fraud` or `Non-Fraud` classification for each eligible transaction, maintaining the association with each original transaction and customer.
2. **AC-2** The fraud adapter reuses the cached prediction boundary, uses compatible RAFM feature encoding and original model output mapping, and handles inference failures without returning stale or cross-transaction results.
3. **AC-3** The chart provides the authenticated RAFM KServe deployment configuration using the selected runtime and existing artifact. The serving selection includes a known prediction reproduced with the actual experiment artifact.

### Implementation Guidance

- Keep the per-transaction boundary through batching and decoding. Use the known original experiment response for parity and reuse the success-only cache from TELCO-2.
- Use the KB MLServer pattern to assess runtime and artifact mount compatibility. Record the selected runtime after inspecting RAFM's format, preprocessor, and expected label decoding.

### Testing Approach

Use the [story test plan](testplan.md) to map all 4 cases to implementation tasks. Exercise public behavior and relevant service boundaries with fixtures before full deployment.

| Acceptance criterion | Test cases |
| --- | --- |
| AC-1 | `TC-FR3-01` |
| AC-2 | `TC-FR3-02` |
| AC-3 | `TC-NFR1-03`, `TC-NFR2-02` |

### Dependencies

| Story | Status | Merged | Risk |
| --- | --- | --- | --- |
| [TELCO-1](../TELCO-1/01-context.md) | Pending at architecture snapshot | No | Seed and query the synthetic telco store. Verify this dependency on the chosen base before planning. |
| [TELCO-2](../TELCO-2/01-context.md) | Pending at architecture snapshot | No | Predict churn from the latest billing cycle. Verify this dependency on the chosen base before planning. |

## Design Context

### Relevant Design Sections

- **components.fraud-model-serving** Use the existing RAFM trained artifact for per-transaction flags and verify serialization and preprocessing before choosing a native runtime or wrapper. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L178–200.
- **components.prediction-tools + components.data-fetch-tool** Callers supply customer IDs. Fetch the associated transaction records behind the shared API and preserve one-to-many result association and cached repeat behavior. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L227–271.
- **integration_patterns.protocols + security_boundaries** Give the RAFM service a configurable endpoint, authentication and network policy, and an existing KServe-compatible artifact URI. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L298–327.
- **Topology** [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd) L11, L12, L14.

```mermaid
flowchart TB
  PredTools -->|Customer IDs| DataFetch
  DataFetch -->|SQL 🔒| DB
  PredTools -->|KServe v2 🔒| FraudModel[KServe: Fraud Model]
```

Open the design spans and the relevant diagram span. Read the cited PRD and KB excerpts as needed to lock interfaces. Start with `architectures/model-serving-gateway.md`, `deployment/helm-kserve-mlserver-sklearn-minio-rawdeployment.md`, `architectures/mcp-tool-integration.md` for implementation patterns. Keep the stock `/plan` citation-read budget.

#### Knowledge-base references

The excerpts below record the design's selected patterns and how Telco will exercise them. The peer paths come from the referenced local KB snapshots. Resolve the source revision when going beyond an excerpt.

- **fraud-model-serving** Design match — Model serving patterns for KServe with native runtime assessment. Reuse KServe runtime/service separation and the explicit inference boundary. Derive typed batch payloads and identifiers from RAFM provenance. KB example — portfolio-manager-agent `deploy/helm/templates/inferenceservice-guidelines-mlp.yaml` and `tools/guidelines/src/app.py` L556–576. Verify with `TC-FR3-02`. [architectures/model-serving-gateway.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/model-serving-gateway.md) L337–433. [portfolio-manager-agent](https://github.com/rh-ai-quickstart/portfolio-manager-agent)
- **fraud-model-serving** Design match — KServe InferenceService deployment patterns with MLServer. Use the named runtime and artifact mount checks as a compatibility example. Reference existing artifact storage and Secret where required. KB example — portfolio-manager-agent `deploy/helm/templates/servingruntime-mlserver.yaml`, `deploy/helm/templates/inferenceservice-guidelines-mlp.yaml`, and `deploy/helm/templates/sa-model-serving.yaml`. Verify with `TC-NFR1-03`, `TC-NFR2-02`. [deployment/helm-kserve-mlserver-sklearn-minio-rawdeployment.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/helm-kserve-mlserver-sklearn-minio-rawdeployment.md) L30–99, L123–138. [portfolio-manager-agent](https://github.com/rh-ai-quickstart/portfolio-manager-agent)
- **prediction-tools** Design match — Tool integration patterns for caching implementation addressing deployment question 1. Reuse cached successful results with transaction-aware identities. Exercise both repeat calls and malformed responses. KB example — ansible-log-analysis `src/alm/tools/loki_tools.py` L127–137. Verify with `TC-FR3-02`. [architectures/mcp-tool-integration.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/mcp-tool-integration.md) L327–373. [ansible-log-analysis](https://github.com/rh-ai-quickstart/ansible-log-analysis)

### PRD Requirements Covered

- **FR-3** Return per-transaction fraud classifications using the existing RAFM model. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–86.
- **NFR-1** Ship a unified OpenShift AI Helm deployment with configurable model endpoints, on-cluster LLM and remote fallback. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–97.
- **NFR-2** Use the existing trained artifacts and keep serving protocol and preprocessing behind the prediction tools. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–88.

### Story Test Plan

[testplan.md](testplan.md) defines 4 test cases. IDs `TC-FR3-01`, `TC-FR3-02`, `TC-NFR1-03`, `TC-NFR2-02`.

## Codebase Context

### Affected Components

#### Telco quickstart scaffold

- **Location:** `chart/`, with [Chart.yaml](../../../chart/Chart.yaml), [values.yaml](../../../chart/values.yaml), and the existing model access test template.
- **Current patterns:** The architecture snapshot has a template chart and no app packages, CI configuration, or project test harness.
- **What changes:** Add a fraud adapter and tests in the existing prediction package. Add RAFM-specific serving resources and values in `chart/`.
- **Existing tests:** Chart lint and render were run against the scaffold. Update the cited package paths, signatures, and checks from the approved prerequisite commits before planning.

### Cited, not opened

| Path | Why |
| --- | --- |
| [Story index](../story-index.md) | Dependency order, source fingerprints, and coverage matrix. |

### Relevant Types and Interfaces

- **IC-2** Structured `fetch_customer_data` and database queries using customer IDs and optional fields.
- **IC-4** `predict_fraud` to the RAFM inference service.
- **IC-10** Rendered Helm deployment and its OpenShift Route, Service, secret, and workload connections.

### Relevant APIs

`predict_fraud(customer_ids)` yields classifications keyed to the original transaction and customer. Discover the experiment's actual feature encoders and model output before locking tensor names and domain mappings.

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

- **Inbound contract:** Validate stored RAFM feature names and encodings against the original trained experiment artifact.
- **Story boundary:** Add the RAFM adapter and chart wiring after shared prediction code exists.
- **Spec vs AC:** Architecture specifies domain labels and transparent caching and leaves runtime fit to implementation.
- **Missing knob:** Lock an evidence-based per-request batch size and explicit artifact and endpoint configuration.
- **Placement:** Existing shared prediction package and `chart/`.
- **Runtime dependency:** Verify the original RAFM model and candidate runtime storage URI before selecting them.
- **Shared-state predicate:** Use the synthetic record identity plus model/feature identity in the scoped cache. Preserve transaction association across batched responses.
