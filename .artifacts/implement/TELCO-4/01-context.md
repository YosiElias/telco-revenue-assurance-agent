# Story Context — TELCO-4

## Story Summary

- **Title:** Score quality of experience for customer locations
- **Type:** [DEV]
- **Jira:** N/A. `TELCO-4` is the local story identifier.
- **Epic:** Telco revenue assurance
- **Feature:** Telco Revenue Assurance Agent v1

### User Story

As a revenue assurance analyst, I want location-level quality scores for customer IDs so that I can compare regional quality with churn and fraud.

### Acceptance Criteria

1. **AC-1** `predict_qoe` accepts customer IDs, uses their seeded assigned location, season, and weather, and returns location-level QoE results associated with the original requests.
2. **AC-2** The QoE adapter reuses the cached prediction boundary. Valid output uses the original Starlink artifact's score semantics and remains correctly associated if predictions are batched. Invalid responses produce domain errors.
3. **AC-3** The chart renders the distinct authenticated QoE KServe deployment using the selected serving option and existing Starlink artifact. A known source prediction supports the selected runtime.

### Implementation Guidance

- Use the saved Starlink artifact and original preprocessing contract. Pass seeded location and climate features through the validated mapper and document the score's unit or scale where proven.
- Parameterize the QoE runtime through the existing Helm values and Make targets. Keep model identity and the external tool contract stable across assessed alternatives.

### Testing Approach

Use the [story test plan](testplan.md) to map all 4 cases to implementation tasks. Exercise public behavior and relevant service boundaries with fixtures before full deployment.

| Acceptance criterion | Test cases |
| --- | --- |
| AC-1 | `TC-FR4-01` |
| AC-2 | `TC-FR4-02` |
| AC-3 | `TC-NFR1-04`, `TC-NFR2-03` |

### Dependencies

| Story | Status | Merged | Risk |
| --- | --- | --- | --- |
| [TELCO-1](../TELCO-1/01-context.md) | Pending at architecture snapshot | No | Seed and query the synthetic telco store. Verify this dependency on the chosen base before planning. |
| [TELCO-2](../TELCO-2/01-context.md) | Pending at architecture snapshot | No | Predict churn from the latest billing cycle. Verify this dependency on the chosen base before planning. |

## Design Context

### Relevant Design Sections

- **components.qoe-model-serving** Reuse the trained satellite-internet QoE artifact. Preserve the design's v1 source-data limitation and choose the serving runtime using the original model and preprocessing evidence. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L202–225.
- **components.prediction-tools + components.data-fetch-tool** Keep IDs as the caller boundary and fetch location and generated empirical context inside the tool. Share cache and protocol abstraction with churn and fraud. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L227–271.
- **integration_patterns.protocols + security_boundaries** Add the QoE KServe v2 endpoint with the same authenticated and configurable serving pattern. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L298–327.
- **Topology** [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd) L11, L12, L15.

```mermaid
flowchart TB
  PredTools -->|Customer IDs| DataFetch
  DataFetch -->|SQL 🔒| DB
  PredTools -->|KServe v2 🔒| QoEModel[KServe: QoE Model]
```

Open the design spans and the relevant diagram span. Read the cited PRD and KB excerpts as needed to lock interfaces. Start with `architectures/model-serving-gateway.md`, `deployment/makefile-multi-image-runtime-type-deploy-switch.md`, `architectures/mcp-tool-integration.md` for implementation patterns. Keep the stock `/plan` citation-read budget.

#### Knowledge-base references

The excerpts below record the design's selected patterns and how Telco will exercise them. The peer paths come from the referenced local KB snapshots. Resolve the source revision when going beyond an excerpt.

- **qoe-model-serving** Design match — Model serving patterns for KServe with native runtime assessment. Reuse a model-specific runtime and validate the actual typed feature and score contract through the KServe boundary. KB example — portfolio-manager-agent `deploy/helm/templates/servingruntime-mlserver.yaml` and `tools/guidelines/src/app.py` L556–576. Verify with `TC-FR4-02`, `TC-NFR2-03`. [architectures/model-serving-gateway.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/model-serving-gateway.md) L337–433. [portfolio-manager-agent](https://github.com/rh-ai-quickstart/portfolio-manager-agent)
- **qoe-model-serving** Design match — Runtime switching strategies for deployment. Reuse Make/Helm delegation with model-specific values for runtime and image. Keep the selected QoE service discoverable in the shared chart. KB example — multimodal-compliance-monitor `Makefile`. Verify with `TC-NFR1-04`. [deployment/makefile-multi-image-runtime-type-deploy-switch.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/makefile-multi-image-runtime-type-deploy-switch.md) L52–95, L139–151. [multimodal-compliance-monitor](https://github.com/rh-ai-quickstart/multimodal-compliance-monitor)
- **prediction-tools** Design match — Tool integration patterns for caching implementation addressing deployment question 1. Reuse bounded result caching keyed to model and effective location input and keep failures retryable. KB example — ansible-log-analysis `src/alm/tools/loki_tools.py` L127–137. Verify with `TC-FR4-02`. [architectures/mcp-tool-integration.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/mcp-tool-integration.md) L327–373. [ansible-log-analysis](https://github.com/rh-ai-quickstart/ansible-log-analysis)

### PRD Requirements Covered

- **FR-4** Return location-level QoE scores using the existing Starlink model. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–86.
- **NFR-1** Ship a unified OpenShift AI Helm deployment with configurable model endpoints, on-cluster LLM and remote fallback. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–97.
- **NFR-2** Use the existing trained artifacts and keep serving protocol and preprocessing behind the prediction tools. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–88.

### Story Test Plan

[testplan.md](testplan.md) defines 4 test cases. IDs `TC-FR4-01`, `TC-FR4-02`, `TC-NFR1-04`, `TC-NFR2-03`.

## Codebase Context

### Affected Components

#### Telco quickstart scaffold

- **Location:** `chart/`, with [Chart.yaml](../../../chart/Chart.yaml), [values.yaml](../../../chart/values.yaml), and the existing model access test template.
- **Current patterns:** The architecture snapshot has a template chart and no app packages, CI configuration, or project test harness.
- **What changes:** Add a QoE adapter in the existing prediction package and QoE-specific serving values/resources in `chart/`.
- **Existing tests:** Chart lint and render were run against the scaffold. Update the cited package paths, signatures, and checks from the approved prerequisite commits before planning.

### Cited, not opened

| Path | Why |
| --- | --- |
| [Story index](../story-index.md) | Dependency order, source fingerprints, and coverage matrix. |

### Relevant Types and Interfaces

- **IC-2** Structured `fetch_customer_data` and database queries using customer IDs and optional fields.
- **IC-5** `predict_qoe` to the Starlink inference service.
- **IC-10** Rendered Helm deployment and its OpenShift Route, Service, secret, and workload connections.

### Relevant APIs

`predict_qoe(customer_ids)` returns location-level scores with request association. Verify the experiment's actual feature contract and output units before planning.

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

- **Inbound contract:** Verify original Starlink input names, empirical categories, dtypes, and score meaning before choosing the wire mapping.
- **Story boundary:** QoE adapter, chart and tests. Regional dashboard aggregation belongs to TELCO-5.
- **Spec vs AC:** Architecture preserves satellite-trained QoE as the v1 input and chooses a compatible serving option during implementation.
- **Missing knob:** Verify candidate serving limits and QoE storage URI with the model artifact.
- **Placement:** Existing prediction package and `chart/`.
- **Runtime dependency:** Locate and inspect the original Starlink artifact and preprocessing.
- **Shared-state predicate:** Include the location and empirical features or their data version in the cache identity.
