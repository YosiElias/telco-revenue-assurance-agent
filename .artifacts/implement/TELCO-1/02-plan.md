# Implementation Plan — TELCO-1

## Summary

Build the first Python workspace as a shared `telco-data-store` package that applies the relational schema, deterministically joins the three pinned datasets, and exposes a schema-hiding customer/transaction fetcher. Add a pgvector 0.5.9 Helm dependency and a seed Job that migrates and seeds through the same entry point used by local integration tests.

## Branch

- **Name:** `qs-factory/test-ai-workflows` (existing TELCO-1 handoff branch)
- **Local Base:** `qs-factory/architect-v1`
- **PR Target:** `main`
- **Worktree note:** the pre-existing deletion of `docs/contracts/tools.json` is outside this story. Resolve or explicitly exclude it before `/code`; do not include it in a TELCO-1 commit.

## Locked Decisions

- **Single Python package:** create `packages/data-store` with package import name `telco_data_store`. This avoids a circular dependency between the generator and fetch tool while keeping separate modules and console entry points for each component.
- **Python runtime and tooling:** Python 3.12+, `uv`, Ruff, pytest, pytest-cov, SQLAlchemy 2 async ORM, Alembic, asyncpg, Pydantic v2, and `huggingface_hub`. Establish the root uv workspace in this story; the later React story adds pnpm/Turborepo.
- **Full-source retention:** store every churn billing cycle, every Starlink row, and every RAFM row in typed source tables. Added join/provenance columns are `customer_id`, synthetic `transaction_id`, source row numbers, and derived customer fields; observed source values and labels are not rewritten.
- **Pinned full datasets:** use HuggingFace revisions `69a99a035871d404e76b3d3c241b149bf9f497a8` for churn, `27941f466ccf12a15f91d22b5dd2247806b767d1` for Starlink, and `c80ac8cd7a60bbdead8f756bbb2481072cf1b345` for RAFM. Full profile file names are `synthetic_customer_data_evenly_distributed.csv`, `starlink_data.csv`, and `telecom_revass_data.csv.xz`.
- **Dataset profiles:** `--profile full` is the deployment default and has no fixture limits; `--profile fixture` accepts explicit local CSV/CSV-XZ paths for integration tests. This keeps fixture limits out of production behavior.
- **Deterministic defaults:** random seed `42`, QoE–churn coupling `0.75`, schema wait timeout `300` seconds, and database write batch size `5_000`. These are implementer defaults exposed as CLI/configuration values.
- **Dollar weight:** compute `customers.dollar_weight` as the mean of all `TotalBillAmount` values for that `CustomerID`; never replace per-cycle bills.
- **Latest-cycle contract:** create a `latest_customer_cycles` SQL view using `ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY billing_cycle_start DESC, source_row_number DESC)`; retain all billing rows.
- **RAFM consistency:** designate only `Plan_Type` as constant per customer. Assign RAFM rows to customers within the same `Plan_Type` pool using a seeded permutation and round-robin distribution, preserving the original Plan_Type on every transaction. Transaction averages remain transaction-level source features.
- **Transaction identity:** derive stable IDs as `rafm-{source_row_number:09d}` because the RAFM source has no transaction ID. This is added metadata, not a source rewrite.
- **Regional assignment:** sample original Starlink coordinates without replacement; group coordinates by deterministic 10-degree latitude/longitude grid cells; identify the grid region with the lowest mean source `qoe_score` at runtime. The poor-QoE region is never hard-coded.
- **Coupling behavior:** with coupling `0`, sample uniformly. With coupling greater than zero, use the configured probability to draw customers whose latest `HasChurned` is true from the lowest-QoE region and customers whose latest label is false from the remaining regions. Coordinates remain original and churn/fraud labels remain unchanged.
- **Season and weather:** generate one season and one weather value per region from that region's empirical Starlink class distribution, falling back to the global empirical distribution for sparse regions. Customers in the same region receive identical values.
- **Required-field repair:** only null or empty required values are repaired by sampling observed values from the same column's empirical distribution. Non-empty source values and labels remain unchanged. If a required column has no observed value, fail with a clear seed error.
- **Idempotency:** load source and derived rows through staging tables and atomically replace the active tables in one database transaction. A `seed_runs` table records a run key based on source revisions, profile, seed, and coupling plus expected counts; rerunning the same configuration leaves the same logical keys and counts.
- **pgvector release:** pin `ai-architecture-charts/pgvector` chart `0.5.9`. Configure `fullnameOverride: telco-pgvector`, Secret name `telco-pgvector`, Secret host `telco-pgvector`, database `telco`, and Service port `5432`.
- **Seed Job shape:** use one post-install/post-upgrade Job with a migration init container and a seed container. The seed container polls `alembic_version` and required table metadata before writing, then runs `telco-seed`.

## Interface Definitions

### New Types

All types live in `packages/data-store/src/telco_data_store/`.

```python
class DatasetSource(BaseModel):
    """A pinned HuggingFace dataset or local fixture file."""
    profile: Literal["fixture", "full"]
    repo_id: str | None
    revision: str | None
    filename: str | None
    local_path: Path | None

class SeedSettings(BaseModel):
    """Validated configuration for a deterministic seed run."""
    database_url: str
    churn_source: DatasetSource
    qoe_source: DatasetSource
    rafm_source: DatasetSource
    profile: Literal["fixture", "full"]
    random_seed: int = 42
    qoe_churn_coupling: float = 0.75
    schema_wait_timeout_seconds: int = 300
    batch_size: int = 5_000

class CustomerDataResult(BaseModel):
    """JSON-safe customer and transaction projections."""
    customers: list[dict[str, JsonValue]]
    transactions: list[dict[str, JsonValue]]
```

Public field allowlists:

- **Customer fields:** `customer_id`, `dollar_weight`, `latitude`, `longitude`, `region`, `season`, `weather`, `plan_type`, `latest_billing_cycle_start`, `latest_total_bill_amount`, `latest_has_churned`.
- **Transaction fields:** `transaction_id`, `customer_id`, `call_duration`, `data_usage`, `sms_count`, `roaming_indicator`, `mobile_wallet_use`, `plan_type`, `cost`, `cellular_location_distance`, `personal_pin_used`, `avg_call_duration`, `avg_data_usage`, `avg_cost`, `fraud`.
- A requested field is projected only onto the record type where it is valid. `fields=None` returns every allowlisted field for that record type.

### Modified Interfaces

No existing application interfaces are modified. The template chart is upgraded from a scaffold to a chart with its first real dependency and seed workload.

### New Functions

```python
def create_customer_data_fetcher(
    session_factory: async_sessionmaker[AsyncSession],
) -> CustomerDataFetcher:
    """Create a schema-hiding fetcher backed by an existing async session factory."""

class CustomerDataFetcher:
    async def fetch_customer_data(
        self,
        customer_ids: Sequence[str],
        fields: Sequence[str] | None = None,
    ) -> CustomerDataResult:
        """Return only requested customers and their transactions.

        Duplicate IDs are removed while preserving request order. Unknown IDs are
        omitted. An empty ID list returns empty lists. Invalid field names raise
        FieldValidationError before any SQL query executes.
        """

class SeedRunner:
    async def run(self) -> SeedRunSummary:
        """Wait for schema, stage all sources, derive joins, and atomically seed."""
```

Console entry points:

```text
telco-migrate — apply Alembic migrations to the configured database.
telco-seed — validate settings, wait for schema, and run SeedRunner.
telco-fetch — CLI wrapper for fetch_customer_data with JSON output.
```

## Test Strategy

### Unit Tests

#### Source parsing and repair
- **Test file:** `packages/data-store/tests/test_sources.py`
- **Contracts to test:** pinned full-source URLs/revisions, local fixture parsing, XZ support, source row provenance, and empirical repair of missing required values.
- **Test pattern:** table-driven pytest tests with temporary fixture files.
- **Mocks needed:** none; HuggingFace network access is not required.

#### Deterministic generator
- **Test file:** `packages/data-store/tests/test_generator.py`
- **Contracts to test:** coordinate sampling without replacement, 10-degree region grouping, lowest-QoE region selection, regional season/weather consistency, coupling-dependent assignment, unchanged labels, RAFM Plan_Type consistency, balanced customer assignment, stable transaction IDs, and dollar-weight/latest-cycle derivation.
- **Test pattern:** deterministic table-driven pytest tests using fixed seed and small in-memory source records.
- **Mocks needed:** none.

#### Fetch field validation
- **Test file:** `packages/data-store/tests/test_fetch.py`
- **Contracts to test:** allowlist validation before SQL, union-field projection behavior, ID de-duplication and order, empty input, and JSON-safe result serialization.
- **Test pattern:** table-driven pytest tests with an in-memory async session factory and SQLite-compatible query construction where possible.
- **Mocks needed:** injected async session factory.

### Integration Tests

#### PostgreSQL seed and fetch
- **Test file:** `packages/data-store/tests/integration/test_seed_and_fetch.py`
- **What it validates:** migrations, schema wait, fixture seed, repeat-seed idempotency, source retention, many-to-one RAFM join, dollar weight, latest-cycle view, regional coupling, and public fetch behavior.
- **Test harness:** `SeedRunner` and `CustomerDataFetcher` against a disposable `pgvector/pgvector:pg17` database; support `TEST_DATABASE_URL` for an externally supplied database.
- **Infrastructure:** started by `make test-integration`; requires Docker or a pre-started PostgreSQL-compatible endpoint.

#### Helm deployment contract
- **Test file:** `packages/data-store/tests/integration/test_chart.py`
- **What it validates:** pgvector 0.5.9 dependency, Service and Secret names, database name, migration init container, seed container command, Secret-key environment references, hook ordering, resource settings, and same image/entry point as the seed container.
- **Test harness:** `helm dependency build`, `helm template`, and YAML parsing from Python.
- **Infrastructure:** local Helm binary; no cluster required.

### Coverage Goals

Cover every public behavioral path through source adapters, generator, seed runner, fetcher, CLI settings, and rendered workload contract. Fixture integration tests must prove the relational and idempotency behavior; full-profile configuration must be tested without downloading all three datasets. Target at least 90% coverage for new code, while treating the full-snapshot run as a separately documented deployment check.

## Task Breakdown

### Task 1: Establish the Python workspace and relational schema
- **Files:** `pyproject.toml`, `uv.lock`, `.gitignore`, `Makefile`, `packages/data-store/pyproject.toml`, `packages/data-store/src/telco_data_store/__init__.py`, `packages/data-store/src/telco_data_store/models.py`, `packages/data-store/alembic.ini`, `packages/data-store/migrations/env.py`, `packages/data-store/migrations/versions/0001_initial_telco_store.py`
- **What:** Create the uv workspace and SQLAlchemy models/migrations for `customers`, `billing_cycles`, `qoe_locations`, `transactions`, `latest_customer_cycles`, and `seed_runs`. Add setup, lint, unit, integration, Helm, and image targets. Include model-level uniqueness and foreign-key constraints.
- **Why:** AC-1, AC-2 — retain full source populations, preserve all billing cycles, and define the latest-cycle view.
- **Commit message:** `feat: add telco data store schema`
- **Status:** Pending

### Task 2: Implement pinned source adapters and deterministic generator
- **Files:** `packages/data-store/src/telco_data_store/sources.py`, `packages/data-store/src/telco_data_store/generator.py`, `packages/data-store/src/telco_data_store/settings.py`, `packages/data-store/tests/test_sources.py`, `packages/data-store/tests/test_generator.py`, `packages/data-store/tests/fixtures/*.csv`
- **What:** Parse local and pinned HuggingFace sources, repair missing required values empirically, compute dollar weights, assign coordinates/regions/weather, apply tunable coupling, and assign RAFM transactions within Plan_Type pools. Add the unit tests that lock these rules.
- **Why:** AC-1, AC-2, AC-3 — preserve sources and labels, enforce joins, and make regional coupling configurable without changing labels.
- **Commit message:** `feat: generate deterministic telco store`
- **Status:** Pending

### Task 3: Implement the idempotent seed runner and CLI
- **Files:** `packages/data-store/src/telco_data_store/seed.py`, `packages/data-store/src/telco_data_store/cli.py`, `packages/data-store/tests/test_seed.py`, `packages/data-store/tests/integration/test_seed_and_fetch.py`
- **What:** Add schema readiness polling, bounded retries, staged bulk loading, atomic table replacement, `seed_runs` accounting, `telco-migrate`, and `telco-seed`. The fixture integration test seeds twice and verifies unchanged keys/counts and source values.
- **Why:** AC-1, AC-2, AC-5 — make retries logical-idempotent and use one bounded entry point locally and in deployment.
- **Commit message:** `feat: add repeatable telco seeder`
- **Status:** Pending

### Task 4: Implement the schema-hiding customer data fetcher
- **Files:** `packages/data-store/src/telco_data_store/fetch.py`, `packages/data-store/src/telco_data_store/cli.py`, `packages/data-store/tests/test_fetch.py`, `packages/data-store/tests/integration/test_seed_and_fetch.py`
- **What:** Add `CustomerDataFetcher.fetch_customer_data`, field allowlists, pre-query validation, ordered ID filtering, per-record projection, and JSON CLI output. Integration tests cover selected fields, invalid fields, unknown IDs, and multiple transactions.
- **Why:** AC-4 — expose a structured tool that cannot leak unrelated rows or accept arbitrary SQL fields.
- **Commit message:** `feat: add customer data fetch tool`
- **Status:** Pending

### Task 5: Add the pgvector dependency, seed image, and Job
- **Files:** `chart/Chart.yaml`, `chart/Chart.lock`, `chart/values.yaml`, `chart/templates/_helpers.tpl`, `chart/templates/seed-job.yaml`, `containers/seed/Containerfile`, `.dockerignore`, `packages/data-store/tests/integration/test_chart.py`
- **What:** Pin pgvector 0.5.9, configure its Secret/Service/database values, add a post-install/post-upgrade migration-and-seed Job with Secret-key env vars and bounded readiness, and build a seed image that runs `telco-seed`. Chart tests assert the deployment contract.
- **Why:** AC-5 — deploy a persistent pgvector-backed store with configured credentials and schema-aware seeding.
- **Commit message:** `feat: deploy seeded pgvector store`
- **Status:** Pending

### Task 6: Add full-profile and fixture separation checks
- **Files:** `packages/data-store/src/telco_data_store/sources.py`, `packages/data-store/src/telco_data_store/settings.py`, `packages/data-store/tests/test_sources.py`, `packages/data-store/tests/integration/test_seed_and_fetch.py`, `README.md`
- **What:** Assert full profile uses the three pinned revisions and exact filenames with no row limits; assert fixture limits exist only when local fixture paths are supplied. Document full and fixture commands, dataset revisions, database Secret requirements, and integration prerequisites.
- **Why:** AC-1 — prove deployment selects the complete approved populations while fixture tests remain small.
- **Commit message:** `test: verify full telco seed profile`
- **Status:** Pending

## Acceptance Criteria Coverage

| AC | Description | Covered by |
|----|-------------|------------|
| AC-1 | Full, label-preserving, repeatable synthetic store | Task 1, Task 2, Task 3, Task 6 |
| AC-2 | Many-to-one RAFM, all-cycle dollar weight, latest-cycle view | Task 1, Task 2, Task 3 |
| AC-3 | Original coordinates, regional consistency, tunable coupling, required fields | Task 2, Task 3 |
| AC-4 | Structured ID and field projection with validation | Task 4 |
| AC-5 | Pinned pgvector chart, Secret-backed schema-aware seed Job, buildable image | Task 3, Task 5 |

## Test Plan Coverage

| TC ID | Title | Covered by Task | Notes |
|-------|-------|-----------------|-------|
| TC-FR1-01 | Repeatable seed and original record retention | Task 3 | Fixture integration seeds twice and compares keys, counts, source fields, and labels. |
| TC-FR1-02 | Mean dollar weight and latest billing cycle | Task 1, Task 2 | Unit derivation and integration query both verify all-cycle mean and latest-row selection. |
| TC-FR1-03 | Geography, weather, and configurable regional coupling | Task 2 | Coupling disabled/enabled runs use the same seed and compare assignments while labels remain fixed. |
| TC-FR1-04 | Required fields and per-customer RAFM values | Task 2 | Missing-value repair and Plan_Type consistency tests cover designated constants. |
| TC-FR1-05 | Fetch by IDs and optional fields | Task 4 | Integration test includes known ID, unknown ID, valid projection, and invalid field. |
| TC-NFR1-01 | Seed Job and database deployment contract | Task 5 | Chart test renders dependency, Service, Secret refs, migration init container, and schema-waiting seed container. |
| TC-NFR3-01 | Deployment seed mode keeps the full input populations | Task 6 | Full-profile test pins revisions and filenames and asserts no fixture limit; full snapshot execution is documented as deployment validation. |

## Scope Baseline

### Intended Feature Changes
- Add a deterministic relational seed for all three approved synthetic datasets.
- Add customer-level derived location, region, weather, season, Plan_Type, and dollar-weight fields.
- Add all-cycle billing, full QoE source, and customer-linked RAFM transaction persistence.
- Add a typed `fetch_customer_data` projection tool.
- Add the pgvector chart dependency, seed image, and schema-aware seed Job.

### Known Supporting Refactoring
- Replace the scaffold chart name/description and template values with Telco-specific names and database/seed configuration.
- Establish the repository's first Python workspace, Make targets, and test harness.

### Affected Interfaces and Components
- Python public interface: `CustomerDataFetcher.fetch_customer_data`.
- Console interfaces: `telco-migrate`, `telco-seed`, and `telco-fetch`.
- Database interface: four source/derived tables plus `latest_customer_cycles` and `seed_runs`.
- Helm interface: `pgvector` values, seed Job values, and seed image configuration.

### Expected Delivery Boundaries
- **Will deliver:** data schema, source adapters, deterministic generator, seeder, fetcher, tests, pgvector dependency, seed Job, and seed image.
- **Will not deliver:** prediction models or prediction-result tables, backend HTTP API, frontend, OGX integration, LLM deployment, OAuth/Route resources, or dashboard metrics.
- **Delivery shape:** one cohesive TELCO-1 feature branch/PR stacked locally on `qs-factory/architect-v1`.

### Prerequisite Rationale
- The scaffold-to-workspace and chart-name changes are required because no application package or real dependency exists on the architecture base. They are contained to the files needed by this story and are covered by the new unit, integration, and Helm tests.

## Risk Assessment

- **Large full seed:** The 1M-row RAFM source can pressure memory and database transactions. Use streaming/staged batches, bulk copy, bounded timeouts, and explicit resource requests; fixture integration must exercise the same code path without full data.
- **HuggingFace availability:** Full-profile execution depends on network access. Pin exact revisions and use local fixtures for deterministic tests; document full deployment checks separately.
- **pgvector naming collisions:** Chart 0.5.9 uses configurable fullname and Secret values. Set `telco-pgvector` consistently for fullname, Service host, and Secret name, and assert all three in the chart test.
- **Plan-Type consistency semantics:** The source has no customer ID and only `Plan_Type` is clearly customer-level metadata. The plan locks that single constant column and preserves it by assigning transactions only within matching Plan_Type pools; `/revise` can expand the set if product owners identify additional constants.
- **Regional coupling realism:** A 10-degree grid is a simple deterministic proxy for nearby areas. It satisfies the cited regional consistency requirement without a new geospatial dependency; coupling tests assert behavior, not a specific named region.
- **Integration infrastructure:** Docker may be unavailable in some validation environments. `make test-integration` must support `TEST_DATABASE_URL` as an explicit override and report the prerequisite clearly rather than silently passing.

## Open Questions

None — `/code` can proceed.
