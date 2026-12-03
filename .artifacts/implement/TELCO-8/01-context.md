# Story Context — TELCO-8

## Story Summary

- **Title:** Verify the three OpenShift demo flows
- **Type:** [QE]
- **Jira:** N/A. `TELCO-8` is the local story identifier.
- **Epic:** Telco revenue assurance
- **Feature:** Telco Revenue Assurance Agent v1

### User Story

As a quickstart reviewer, I want repeatable end-to-end checks for the analyst's three demo questions so that I can verify the deployed integration and its evidence.

### Acceptance Criteria

1. **AC-1** The automated demo checks use a known synthetic input, trigger scoring, verify the resulting metrics, and ask why churn is high. The assertions cover evidence from the relevant models, affected records, and the dollar-weight review order.
2. **AC-2** Additional checks ask about fraud/churn overlap and the priority region. They verify the fixture-derived evidence, distinguish model dimensions, and check that advice remains a recommendation.
3. **AC-3** The test harness can be validated locally with a fixture endpoint. After the Factory deploys to OpenShift, the same checks exercise the authenticated Route, PostgreSQL, configured OGX/vLLM, and all three real serving endpoints, with model artifact access satisfied by TELCO-7. Report local and cluster results independently.

### Implementation Guidance

- Assert known keys, counts, rank ordering, and evidence instead of requiring fixed LLM wording. Select fixture-derived worst and priority regions.
- Parameterize the target Route, authentication and selected LLM profile. Validate the scenario harness against fixtures before deployment. Keep OpenShift execution pending until the Factory deploy and real prerequisites are available; model artifact access is a satisfied TELCO-7 prerequisite rather than an external missing condition.
- Verify Helm status and use the application or its supported Helm/Make entry points for live checks. Report missing credentials or unreachable services as test preconditions with evidence.

### Testing Approach

Use the [story test plan](testplan.md) to map all 4 cases to implementation tasks. Exercise public behavior and relevant service boundaries with fixtures before full deployment.

| Acceptance criterion | Test cases |
| --- | --- |
| AC-1 | `TC-FR7-01` |
| AC-2 | `TC-FR7-02`, `TC-FR7-03` |
| AC-3 | `TC-NFR1-08` |

### Dependencies

| Story | Status | Merged | Risk |
| --- | --- | --- | --- |
| [TELCO-5](../TELCO-5/01-context.md) | Pending at architecture snapshot | No | Run scoring and view revenue assurance metrics. Verify this dependency on the chosen base before planning. |
| [TELCO-6](../TELCO-6/01-context.md) | Pending at architecture snapshot | No | Investigate the dashboard results with OGX chat. Verify this dependency on the chosen base before planning. |
| [TELCO-7](../TELCO-7/01-context.md) | Pending at architecture snapshot | No | Provision AWS-compatible model artifact storage. Verify this dependency on the chosen base before planning. |

## Design Context

### Relevant Design Sections

- **testing_strategy** Use focused and integration tests built in prior stories plus automation for the three architecture-defined canned questions. Keep Helm validation in the normal check profile. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L332–354.
- **integration_patterns.data_flows + integration_patterns.security_boundaries** Verify seeded data through the dashboard and authenticated chat/tool paths, with separately observable evidence for each model and chosen LLM profile. Use the full diagram as the deployment wiring reference. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L307–327.
- **Topology** [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd) L3–16.

The full graph governs the end-to-end checks.

Open the design spans and the relevant diagram span. Read the cited PRD and KB excerpts as needed to lock interfaces. Keep the stock `/plan` citation-read budget.

### PRD Requirements Covered

- **FR-5** Let analysts trigger scoring on demand and view persisted churn, fraud, and regional QoE summaries. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L21–31.
- **FR-6** Let analysts investigate the three models together in chat and receive evidence, revenue-at-risk ranking, and advice. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L21–36.
- **FR-7** Verify the three canned analyst questions against synthetic data and all three prediction tools. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L13–36.
- **NFR-1** Ship a unified OpenShift AI Helm deployment with configurable model endpoints, on-cluster LLM and remote fallback. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–97.
- **NFR-2** Use the existing trained artifacts and keep serving protocol and preprocessing behind the prediction tools. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–88.
- **NFR-3** Keep demo scale and v1 boundaries, including the full datasets, on-demand runs, and no numeric chat latency target. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–117.

### Story Test Plan

[testplan.md](testplan.md) defines 4 test cases. IDs `TC-FR7-01`, `TC-FR7-02`, `TC-FR7-03`, `TC-NFR1-08`.

## Codebase Context

### Affected Components

#### Telco quickstart scaffold

- **Location:** `chart/`, with [Chart.yaml](../../../chart/Chart.yaml), [values.yaml](../../../chart/values.yaml), and the existing model access test template.
- **Current patterns:** The architecture snapshot has a template chart and no app packages, CI configuration, or project test harness.
- **What changes:** Add the quickstart's repeatable end-to-end scenarios and fixture support in its existing test layout. Leave CI scheduling and cluster installation to Factory skills.
- **Existing tests:** Chart lint and render were run against the scaffold. Update the cited package paths, signatures, and checks from the approved prerequisite commits before planning.

### Cited, not opened

| Path | Why |
| --- | --- |
| [Story index](../story-index.md) | Dependency order, source fingerprints, and coverage matrix. |

### Relevant Types and Interfaces

- **IC-1** Data generation and seed Job to PostgreSQL.
- **IC-3** `predict_churn` to the churn inference service.
- **IC-4** `predict_fraud` to the RAFM inference service.
- **IC-5** `predict_qoe` to the Starlink inference service.
- **IC-6** React and FastAPI scoring and metrics REST contracts with PostgreSQL aggregation.
- **IC-7** React and FastAPI analyst-chat REST contract.
- **IC-8** FastAPI and OGX session integration, with OpenAI-compatible LLM inference.
- **IC-9** OGX Python SDK registry and dispatch for the four domain tools.
- **IC-10** Rendered Helm deployment and its OpenShift Route, Service, secret, and workload connections.

### Relevant APIs

Treat deployed dashboard/chat behavior, metrics API, the configured model-service contracts, and Helm/application health entry points as the externally visible verification surface.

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
4. `make test-integration` — exercise the scenario runner against fixture endpoints and verify diagnostic output.
5. `make helm-depend` — build from the locked chart dependencies.
6. `make helm-lint` — lint the chart.
7. `make helm-template` — render the chart and run the story's manifest assertions.

Use the Factory deployment verification entry point for live execution after deploy. Record the cluster results separately from local `/validate`.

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

- **Inbound contract:** Use the public endpoints and typed responses delivered by TELCO-5 and TELCO-6. Refresh the actual signatures and test conventions before `/plan`.
- **Story boundary:** Executable acceptance scenarios and repeatable verification. Other stories provide the behavior and Helm resources.
- **Spec vs AC:** N/A (the architecture testing strategy explicitly names all three scenarios).
- **Missing knob:** Find the Factory-approved test Route, test credentials, and LLM profile at cluster execution time.
- **Placement:** Reuse the test runner and test infrastructure from the preceding work.
- **Runtime dependency:** Real OpenShift, trained model endpoints, TELCO-7 artifact access, and a supported LLM profile are required for live execution. Fixture verification is available before deploy.
- **Shared-state predicate:** Use repeatable seed/scoring fixtures isolated from other runs and avoid customer-account side effects.
