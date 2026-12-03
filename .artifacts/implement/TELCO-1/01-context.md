# Story Context — TELCO-1

## Story Summary

- **Title:** Seed and query the synthetic telco store
- **Type:** [DEV]
- **Jira:** N/A. `TELCO-1` is the local story identifier.
- **Epic:** Telco revenue assurance
- **Feature:** Telco Revenue Assurance Agent v1

### User Story

As a revenue assurance analyst, I want a realistic synthetic store with queryable customer and transaction facts so that scoring and investigation work on consistent inputs.

### Acceptance Criteria

1. **AC-1** A seed run builds the synthetic store from the three architecture-listed datasets, retaining the full billing, RAFM, and QoE source populations for the design's joins and location sampling. Source trained-on fields and labels are preserved. Repeating the same run preserves the logical record set.
2. **AC-2** Each RAFM transaction is linked to one customer, and customers may have many transactions. Each customer's dollar weight is the mean of the original `TotalBillAmount` across all its cycles. The latest-cycle view uses the latest `BillingCycleStart` and all cycles remain queryable.
3. **AC-3** Regional assignments use original Starlink coordinates, nearby locations form regions, and generated season and weather use observed classes with regional consistency. Changing the configured QoE–churn coupling changes assignment behavior without changing churn or fraud labels. Required fields are populated and RAFM metadata designated constant per customer remains consistent.
4. **AC-4** `fetch_customer_data` takes customer IDs and optional fields and returns structured customer and transaction records for those IDs. Invalid fields are rejected and unknown IDs do not expose unrelated rows.
5. **AC-5** The quickstart chart pins the selected `pgvector` release for PostgreSQL and renders a seeding Job that uses configured Secret references and waits for the schema. The buildable seed image runs the same seeding entry point as the local integration check.

### Implementation Guidance

- Preserve full production ingestion independently of the small test fixtures. Keep original source rows and label provenance, retain the full QoE source population for sampling, and distinguish all-cycle dollar weight from the latest-cycle view.
- Use a bounded, retryable seed process against a ready schema with a clear completion or failure. Prove the many-to-one relation and preserve unchanged trained fields while applying required data repair and region assignment.
- Verify the selected `pgvector` version, values, Service and Secret keys before locking them. Use the subchart's provisioned database and Secret or documented existing Secret wiring. [Factory chart catalog](../../../../../core/skills/rh-qs-architect/references/ai-architecture-charts.md) · [Shared chart repository](https://github.com/rh-ai-quickstart/ai-architecture-charts)

### Testing Approach

Use the [story test plan](testplan.md) to map all 7 cases to implementation tasks. Exercise public behavior and relevant service boundaries with fixtures before full deployment.

| Acceptance criterion | Test cases |
| --- | --- |
| AC-1 | `TC-FR1-01`, `TC-NFR3-01` |
| AC-2 | `TC-FR1-02` |
| AC-3 | `TC-FR1-03`, `TC-FR1-04` |
| AC-4 | `TC-FR1-05` |
| AC-5 | `TC-NFR1-01` |

### Dependencies

This story starts on the approved architecture checkout.

## Design Context

### Relevant Design Sections

- **components.database** Use the selected `pgvector` subchart as a relational PostgreSQL database and keep the full source populations. The diagram orders generation into a ready database. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L128–150.
- **components.data-fetch-tool + components.data-generator** Use Python and SQLAlchemy async for the data-fetch tool, expose IDs plus an optional field list, and keep table and schema details internal. Seed from `Omer1234567/telco-churn-synthetic` (~113k billing cycles), `fenar/starlink` (100k location samples), and `fenar/revenue_assurance` (1M transactions). Preserve the generator's regional rules, tunable coupling, and per-customer consistency. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L253–295.
- **integration_patterns.security_boundaries** Use OpenShift Secret references for PostgreSQL credentials. Keep the template chart, add its first real dependency and seed resources, and use OpenShift AI as the application deployment target. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L297–327.
- **Topology** [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd) L12, L16.

```mermaid
flowchart TB
  DataFetch -->|SQL 🔒| DB
  DataGen[Data Generator] -->|SQL| DB
```

Open the design spans and the relevant diagram span. Read the cited PRD and KB excerpts as needed to lock interfaces. Start with `components/pgvector.md`, `deployment/helm-seed-job-dual-curl-python-rag-ingestion.md`, `components/fastapi-backend.md` for implementation patterns. Keep the stock `/plan` citation-read budget.

#### Knowledge-base references

The excerpts below record the design's selected patterns and how Telco will exercise them. The peer paths come from the referenced local KB snapshots. Resolve the source revision when going beyond an excerpt.

- **database** Design match — PostgreSQL deployment patterns for relational data with synthetic data seeding strategies. Reuse the dependency with a PVC and Secret-backed PostgreSQL configuration. Use the documented seed loader and SQL connection patterns for persistent relational records. KB example — ai-virtual-agent `deploy/cluster/helm/Chart.yaml` and `deploy/cluster/helm/templates/deployment.yaml`, plus data-governance-co-pilot `helm/pgvector/templates/data-loader-job.yaml`. Verify with `TC-NFR1-01`, `TC-FR1-05`. [components/pgvector.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/components/pgvector.md) L78–119, L473–514. [ai-virtual-agent](https://github.com/rh-ai-quickstart/ai-virtual-agent) · [data-governance-co-pilot](https://github.com/rh-ai-quickstart/data-governance-co-pilot)
- **data-generator** Design match — Data seeding job patterns for synthetic dataset generation addressing deployment question 2. Reuse Job completion and readiness ordering with a Python relational seed command, and fit its requests and retries to the full fixture-independent Telco dataset size. KB example — llm-cpu-serving `helm/templates/init_job.yaml` and `helm/templates/rag-seed-job.yaml`. Verify with `TC-FR1-01`, `TC-NFR1-01`. [deployment/helm-seed-job-dual-curl-python-rag-ingestion.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/helm-seed-job-dual-curl-python-rag-ingestion.md) L28–43, L84–111, L165–179. [llm-cpu-serving](https://github.com/rh-ai-quickstart/llm-cpu-serving)
- **data-fetch-tool** Design match — Database access patterns with SQLAlchemy async for structured queries. Reuse SQLAlchemy async sessions and Alembic connection handling. Put ID and field validation outside the SQL query and share the structured fetch with direct callers. KB example — ai-virtual-agent `backend/app/database.py` and `backend/migrations/env.py`. Verify with `TC-FR1-05`. [components/fastapi-backend.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/components/fastapi-backend.md) L153–190. [ai-virtual-agent](https://github.com/rh-ai-quickstart/ai-virtual-agent)

### PRD Requirements Covered

- **FR-1** Seed and query the synthetic telco data using the three experiment datasets and the specified join and generation rules. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L38–69.
- **NFR-1** Ship a unified OpenShift AI Helm deployment with configurable model endpoints, on-cluster LLM and remote fallback. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–97.
- **NFR-3** Keep demo scale and v1 boundaries, including the full datasets, on-demand runs, and no numeric chat latency target. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–117.

### Story Test Plan

[testplan.md](testplan.md) defines 7 test cases. IDs `TC-FR1-01`, `TC-FR1-02`, `TC-FR1-03`, `TC-FR1-04`, `TC-FR1-05`, `TC-NFR1-01`, `TC-NFR3-01`.

## Codebase Context

### Affected Components

#### Telco quickstart scaffold

- **Location:** `chart/`, with [Chart.yaml](../../../chart/Chart.yaml), [values.yaml](../../../chart/values.yaml), and the existing model access test template.
- **Current patterns:** The architecture snapshot has a template chart and no app packages, CI configuration, or project test harness.
- **What changes:** Seed code, migrations, and data-access package are new. Candidate locations are `packages/data-generator/` and `packages/data-fetch-tool/`. Establish the initial Python 3.12+ uv workspace, Ruff, pytest and coverage, useful `.gitignore` entries for generated files, and runnable Make targets as part of delivering this story. The UI story adds pnpm/Turborepo and React workspace checks.
- **Existing tests:** Chart lint and render were run against the scaffold. This story establishes the first application tests.

### Cited, not opened

| Path | Why |
| --- | --- |
| [Story index](../story-index.md) | Dependency order, source fingerprints, and coverage matrix. |

### Relevant Types and Interfaces

- **IC-1** Data generation and seed Job to PostgreSQL.
- **IC-2** Structured `fetch_customer_data` and database queries using customer IDs and optional fields.
- **IC-10** Rendered Helm deployment and its OpenShift Route, Service, secret, and workload connections.

### Relevant APIs

`fetch_customer_data(customer_ids, fields)` is a typed Python tool with optional field projection. The seeding command accepts configured sources, database settings, and the regional-coupling setting. Exact CLI flags, result shape, RAFM consistency columns, and a reproducible fixture seed belong in `02-plan.md` and tests.

## Repository Topology

- **Origin:** `rh-ai-quickstart/telco-revenue-assurance-agent`
- **Type:** Direct based on the configured Git origin. The GitHub `isFork` field was unavailable during handoff.
- **Default PR target:** `main`, confirmed from `origin/HEAD`.
- **Local base:** `qs-factory/architect-v1`, backed by `origin/qs-factory/architect-v1`. Use the existing `qs-factory/test-ai-workflows` branch for this story.

## Validation Profile

### Commit Format

- **Pattern:** `feat: <description>` for new behavior, `test: <description>` for the QE tests.
- **Discovered from:** Conventional commit messages on the Telco branch. The test-only story uses the corresponding conventional type.

### Pre-PR Checks (ordered)

The scaffold passes `helm lint chart` and `helm template telco-revenue-assurance-agent chart`. The app targets below are deliverables of the first workspace and data tasks. Apply package-level checks as soon as their packages exist.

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

- **Inbound contract:** Lock field names, record grouping, and invalid or missing ID behavior on the proposed public tool. Customer IDs and optional field names are fixed.
- **Story boundary:** Schema, generator, data fetch, and pgvector/seed Job. Later stories add prediction results and app APIs.
- **Spec vs AC:** The BOM lists database and generator as mutual dependencies. Use the diagram's generator → PostgreSQL edge for data flow and wait for schema readiness before seeding.
- **Missing knob:** Set documented defaults for the generator seed, coupling strength, and constant RAFM columns based on the cited inputs.
- **Placement:** New Python workspace. Lock module names during `/plan`.
- **Runtime dependency:** Check published pgvector chart values and a disposable PostgreSQL instance for integration tests.
- **Shared-state predicate:** Define the fixture-verifiable unique keys and transaction/retry behavior that keep repeated seeding consistent.
