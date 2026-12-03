# Story Context — TELCO-5

## Story Summary

- **Title:** Run scoring and view revenue assurance metrics
- **Type:** [DEV]
- **Jira:** N/A. `TELCO-5` is the local story identifier.
- **Epic:** Telco revenue assurance
- **Feature:** Telco Revenue Assurance Agent v1

### User Story

As a revenue assurance analyst, I want to run scoring and view its summary metrics so that I can see churn, fraud, and regional quality before investigating further.

### Acceptance Criteria

1. **AC-1** An authorized analyst can trigger an on-demand scoring run through the dashboard and FastAPI. The run calls the three validated prediction tools over the synthetic store, persists the results through the backend, and exposes its outcome to the analyst.
2. **AC-2** The metrics API aggregates persisted results from PostgreSQL. The dashboard displays overall churn rate, fraud count, average QoE by region, and the computed worst region. Results update after a successful run.
3. **AC-3** The UI reports empty, in-progress, and failed scoring states. A failed run does not replace previously published complete metrics with partial results.
4. **AC-4** The chart renders app image references, Services, and the OpenShift Route with the required Frontend → Backend OAuth2/RHOAI boundary and Secret-backed database access. The React/Vite and FastAPI applications build with the selected workspace tooling.

### Implementation Guidance

- Keep production scoring on demand, across the full intended data set. Separate aggregate queries from any LLM path and keep the three source-model dimensions distinct.
- Let TanStack Query load the metrics and invalidate the relevant metric query when a completed scoring run publishes new results. Reuse an observable scoring state model for the UI and API.
- Use OpenShift OAuth2/RHOAI auth and the architecture's Route, Service, and database boundaries. Chart defaults must render without LLM resources from the next story.

### Testing Approach

Use the [story test plan](testplan.md) to map all 4 cases to implementation tasks. Exercise public behavior and relevant service boundaries with fixtures before full deployment.

| Acceptance criterion | Test cases |
| --- | --- |
| AC-1 | `TC-FR5-01` |
| AC-2 | `TC-FR5-02` |
| AC-3 | `TC-FR5-03` |
| AC-4 | `TC-NFR1-05` |

### Dependencies

| Story | Status | Merged | Risk |
| --- | --- | --- | --- |
| [TELCO-1](../TELCO-1/01-context.md) | Pending at architecture snapshot | No | Seed and query the synthetic telco store. Verify this dependency on the chosen base before planning. |
| [TELCO-2](../TELCO-2/01-context.md) | Pending at architecture snapshot | No | Predict churn from the latest billing cycle. Verify this dependency on the chosen base before planning. |
| [TELCO-3](../TELCO-3/01-context.md) | Pending at architecture snapshot | No | Predict fraud for each transaction. Verify this dependency on the chosen base before planning. |
| [TELCO-4](../TELCO-4/01-context.md) | Pending at architecture snapshot | No | Score quality of experience for customer locations. Verify this dependency on the chosen base before planning. |

## Design Context

### Relevant Design Sections

- **technology_stack + components.frontend** React 19 and TypeScript with Vite and TanStack Router/Query. Provide the user-visible dashboard scoring flow and REST-based metrics over the backend. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L8–39.
- **components.backend** Use FastAPI with Python 3.12+, Pydantic v2 and SQLAlchemy async. The backend owns on-demand scoring, direct database aggregates, and tool calls. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L41–65.
- **integration_patterns.data_flows + integration_patterns.security_boundaries** The dashboard metrics flow is Frontend → Backend → PostgreSQL. Wire it through the route and authorized REST boundary with configured database credentials. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L307–327.
- **Topology** [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd) L3, L4, L5, L6.

```mermaid
flowchart TB
  User -->|HTTP| Route[OpenShift Route]
  Route --> Frontend[React Dashboard]
  Frontend -->|REST 🔒| Backend[FastAPI API]
  Backend -->|SQL 🔒| DB{{PostgreSQL + pgvector}}
```

Open the design spans and the relevant diagram span. Read the cited PRD and KB excerpts as needed to lock interfaces. Start with `components/react-frontend.md`, `components/fastapi-backend.md` for implementation patterns. Keep the stock `/plan` citation-read budget.

#### Knowledge-base references

The excerpts below record the design's selected patterns and how Telco will exercise them. The peer paths come from the referenced local KB snapshots. Resolve the source revision when going beyond an excerpt.

- **frontend** Design match — React UI component patterns with TanStack Router/Query for dashboard and chat. Reuse TanStack route guards, typed service and query hooks, and keyed invalidation when scoring publishes results. Exercise user-visible loading and failure behavior with React tests. KB example — ai-virtual-agent frontend `src/routes/__root.tsx` and `src/routes/_protected/route.tsx`; multi-agent-loan-origination frontend `services/applications.ts` and `hooks/use-applications.ts` (paths as scoped in KB). Verify with `TC-FR5-02`, `TC-FR5-03`. [components/react-frontend.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/components/react-frontend.md) L51–95, L230–255, L354–365. [ai-virtual-agent](https://github.com/rh-ai-quickstart/ai-virtual-agent) · [multi-agent-loan-origination](https://github.com/rh-ai-quickstart/multi-agent-loan-origination)
- **backend** Design match — FastAPI backend patterns for agent orchestration, tool execution, and database access. Reuse lifespan-managed async connections and request-scoped database sessions for typed API handlers. Aggregate stored results with the SQLAlchemy layer. KB example — ai-virtual-agent `backend/app/database.py` and product-recommender-system `backend/src/routes/health.py`. Verify with `TC-FR5-01`, `TC-NFR1-05`. [components/fastapi-backend.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/components/fastapi-backend.md) L141–190, L948–978. [ai-virtual-agent](https://github.com/rh-ai-quickstart/ai-virtual-agent) · [product-recommender-system](https://github.com/rh-ai-quickstart/product-recommender-system)

### PRD Requirements Covered

- **FR-2** Return per-customer churn predictions from the latest billing cycle using the existing churn model. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L64–86.
- **FR-3** Return per-transaction fraud classifications using the existing RAFM model. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–86.
- **FR-4** Return location-level QoE scores using the existing Starlink model. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–86.
- **FR-5** Let analysts trigger scoring on demand and view persisted churn, fraud, and regional QoE summaries. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L21–31.
- **NFR-1** Ship a unified OpenShift AI Helm deployment with configurable model endpoints, on-cluster LLM and remote fallback. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–97.
- **NFR-3** Keep demo scale and v1 boundaries, including the full datasets, on-demand runs, and no numeric chat latency target. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–117.

### Story Test Plan

[testplan.md](testplan.md) defines 4 test cases. IDs `TC-FR5-01`, `TC-FR5-02`, `TC-FR5-03`, `TC-NFR1-05`.

## Codebase Context

### Affected Components

#### Telco quickstart scaffold

- **Location:** `chart/`, with [Chart.yaml](../../../chart/Chart.yaml), [values.yaml](../../../chart/values.yaml), and the existing model access test template.
- **Current patterns:** The architecture snapshot has a template chart and no app packages, CI configuration, or project test harness.
- **What changes:** Implement FastAPI under `packages/api/` and React under `packages/ui/`, following the existing workspace created by the prerequisite stories. Add the pnpm/Turborepo setup for web tooling, app Containerfiles, and chart resources in this story.
- **Existing tests:** Chart lint and render were run against the scaffold. Update the cited package paths, signatures, and checks from the approved prerequisite commits before planning.

### Cited, not opened

| Path | Why |
| --- | --- |
| [Story index](../story-index.md) | Dependency order, source fingerprints, and coverage matrix. |

### Relevant Types and Interfaces

- **IC-2** Structured `fetch_customer_data` and database queries using customer IDs and optional fields.
- **IC-3** `predict_churn` to the churn inference service.
- **IC-4** `predict_fraud` to the RAFM inference service.
- **IC-5** `predict_qoe` to the Starlink inference service.
- **IC-6** React and FastAPI scoring and metrics REST contracts with PostgreSQL aggregation.
- **IC-10** Rendered Helm deployment and its OpenShift Route, Service, secret, and workload connections.

### Relevant APIs

Lock REST contracts for requesting a scoring run, observing its outcome, and reading dashboard aggregate results. Reuse the tools' ID-based public calls and SQL access from prior stories.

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
8. `make build-all-images` — build the applicable Containerfiles using the configured image builder.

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

- **Inbound contract:** Lock scoring and metrics REST request, result, and error shapes together with React consumers in `/plan`.
- **Story boundary:** Dashboard scoring and metrics plus its deployment wiring. Chat is TELCO-6.
- **Spec vs AC:** N/A (the architecture and PRD agree on on-demand scoring and direct dashboard aggregates).
- **Missing knob:** Choose a deterministic definition for the computed worst-region summary and tie cases that follows the approved metrics.
- **Placement:** FastAPI and React packages in the uv/pnpm/Turborepo workspace.
- **Runtime dependency:** Use the already wired data and model test endpoints for integration. Real cluster authentication is verified in TELCO-8.
- **Shared-state predicate:** Select clear run and result persistence semantics so a failed or retried run cannot publish incomplete metrics as a successful run.
