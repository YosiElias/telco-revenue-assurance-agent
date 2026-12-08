# packages/data — public API

**If a symbol is not in this file, it is private.** Component subagents
consume `data` through this index only — never read or import from its
source internals (`data.models` is deliberately not re-exported; ORM classes
never appear in the public API). Import as `from data import ...`.

This index implements `contracts/data-api.md`; when the two disagree, the
contract wins and this file needs amending.

## Environment

`DatabaseSettings` (subclass of `common.settings.BaseAppSettings`) reads:

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `POSTGRES_HOST` | yes | — | database host (in-cluster: the pgvector service) |
| `POSTGRES_PORT` | yes | — | database port |
| `POSTGRES_DB` | yes | — | database name |
| `POSTGRES_USER` | yes | — | database user |
| `POSTGRES_PASSWORD` | yes | — | database password (may be present-but-empty) |
| `DB_POOL_SIZE` | no | `8` | engine pool size |
| `DB_MAX_OVERFLOW` | no | `8` | engine pool overflow |
| `DB_STATEMENT_TIMEOUT` | no | `60000` | statement/pool/connect timeout, milliseconds |
| `EXPECTED_MIGRATION_VERSION` | no | `001` | the Alembic head consumers gate on |

All five `POSTGRES_*` variables are required: the class is instantiated in
startup code only (never at import), and a missing variable fails there with
an error naming it. The DSN — `postgresql+asyncpg://` for the app, the
`postgresql+psycopg2://` variant for Alembic — is assembled from these parts
in exactly one place (`data.config`); nothing else builds or rewrites a DSN.

```python
from data import DatabaseSettings

settings = DatabaseSettings()  # startup only; raises naming the missing variable
settings.async_dsn  # postgresql+asyncpg://...
settings.sync_dsn  # postgresql+psycopg2://... (Alembic only)
settings.expected_migration_version  # "001"
```

## Engine, sessions, and gating

```python
from data import DatabaseManager, get_database_manager, get_db, set_database_manager


class DatabaseManager:
    def __init__(
        self, settings: DatabaseSettings | None = None, *, engine: AsyncEngine | None = None
    ) -> None: ...
    @property
    def engine(self) -> AsyncEngine: ...
    def session(self) -> AsyncSession: ...  # worker mode: async with manager.session()
    async def health_check(self) -> bool: ...  # bounded SELECT 1 (False when unreachable)
    async def wait_for_migration(self, expected_version: str, timeout: float) -> None: ...
    async def dispose(self) -> None: ...
```

- `get_database_manager()` builds the process-wide manager lazily from the
  environment (startup, never import). `set_database_manager(...)` replaces
  or clears it (app lifespan, tests).
- `wait_for_migration` blocks until the Alembic head equals
  `expected_version`. On timeout with no version stamp it raises
  `UpstreamUnavailableError` (dependency `database`); on a present-but-
  different head it raises `InternalError` naming both versions. Gate before
  first use: `await manager.wait_for_migration(settings.expected_migration_version, 30.0)`.
- `get_db()` is the FastAPI request-path dependency. Driven as FastAPI drives
  dependencies-with-yield, it **commits on clean exit and rolls back on
  error** — the request path owns the transaction.

```python
from data import get_db
from fastapi import Depends


@router.post("/things")
async def create_thing(session: AsyncSession = Depends(get_db)) -> Thing: ...
```

## The DataService protocol

`DataService` (a `typing.Protocol`, `runtime_checkable`) is the frozen
18-method surface from `contracts/data-api.md` §3. Two implementations ship:

- `SqlAlchemyDataService(session, *, engine=None, chunk_size=500,
  statement_timeout_ms=60000)` — the provider. `session` is **injected**
  (request paths pass the `get_db` session; the scoring worker passes
  `async with manager.session()`); the service never creates, commits or
  closes a session. `engine` (the health-probe target) defaults to the
  process manager's; `chunk_size` bounds every `IN` list.
- `InMemoryDataService()` — the shipped fake. Satisfies the same protocol;
  `packages/predictions` and `packages/api` test against it.

```python
from data import DataService, InMemoryDataService, SqlAlchemyDataService

service: DataService = SqlAlchemyDataService(session, engine=manager.engine)
fake: DataService = InMemoryDataService()
fake.seed_customers([...CustomerRecord...])       # test seeding (outside the protocol)
fake.seed_transactions([...TransactionRecord...])
```

### Methods (semantics summary — full text in contracts/data-api.md)

| Method | Notes |
|---|---|
| `health_check() -> bool` | bounded SELECT 1; False, never hangs, when unreachable |
| `fetch_customers(customer_ids, fields=None)` | all cycle rows, input order then `BillingCycleStart` asc; every row exactly once; unknown ids absent |
| `search_customers(filters, fields=None, limit=None)` | whitelisted filters; ordered by `CustomerID, BillingCycleStart`; SQL LIMIT |
| `fetch_transactions(transaction_ids, fields=None)` | input order; consumer aligns by `id` |
| `fetch_transactions_by_customer(customer_ids, fields=None)` | input customer order, then id asc |
| `fetch_churn_features(customer_ids)` | latest-cycle-per-customer (max `BillingCycleStart`, tie: lowest id), one row per existing customer |
| `fetch_customer_locations(customer_ids)` | per-customer QoE inputs, input order |
| `get_metrics_summary() -> MetricsSummary` | SQL-side aggregates from the latest **completed** run; all None when none exists |
| `create_scoring_run() -> ScoringRunRecord` | new run, `pending`, zero counters |
| `update_scoring_run(run_id, *, status=None, total_customers=None, processed_customers=None, failed_customers=None, error=None, finished=False)` | partial update; `None` = unchanged; `finished=True` stamps `finished_at` |
| `get_scoring_run(run_id) -> ScoringRunRecord \| None` | queryable after restarts |
| `list_scoring_runs()` | most recent first (`created_at` desc) |
| `record_predictions(run_id, predictions) -> int` | upsert keyed by (run, model, customer, transaction); returns rows written (inserts + replacements) |
| `create_chat_session() -> ChatSessionRecord` | |
| `get_chat_session(session_id) -> ChatSessionRecord \| None` | None when missing |
| `list_chat_sessions()` | most recent first |
| `append_chat_messages(session_id, messages) -> list[ChatMessageRecord]` | positions 1-based monotonic; **raises `NotFoundError`** when the session is missing (the only raising read/write on chat) |
| `list_chat_messages(session_id)` | position asc; `[]` for an unknown session |

### Errors raised

From `common.errors`, never bare exceptions:

- `ValidationError` — unknown field or filter name (before any SQL runs).
- `NotFoundError` — `append_chat_messages` on a missing session;
  `update_scoring_run` / `record_predictions` on a missing run id.
- `UpstreamUnavailableError` (dependency `database`) — connection failure,
  statement/pool timeout inside a service method.
- `wait_for_migration`: `UpstreamUnavailableError` (never stamped) /
  `InternalError` (version mismatch) as described above.

## Records

All Pydantic models on `common.models.BaseModel` (verbatim field names,
unknown fields rejected), fully materialized inside the caller's session —
after the session closes every declared field is plain data.

`CustomerRecord`, `TransactionRecord`, `ChurnFeaturesRecord`,
`CustomerLocationRecord`, `RegionQoe`, `MetricsSummary`, `ScoringRunRecord`,
`PredictionWrite`, `ChatSessionRecord`, `ChatMessageRecord`,
`ChatMessageWrite`, plus the literals `ScoringStatus`, `PredictionModel`,
`ChatRole`.

**Projection rule:** `CustomerRecord` / `TransactionRecord` fields are
`X | None = None` — `None` means *not fetched under a `fields` projection*,
never a stored NULL. A full fetch (`fields=None`) populates every field.
Field names for `fields` resolve against `CustomerRecord.model_fields` /
`TransactionRecord.model_fields` (the schema's column names verbatim).

**Metric definitions** (SQL-side; the fake mirrors them):

- `customers_scored` — distinct customers with a churn or qoe prediction in
  the run; `transactions_scored` — fraud predictions (transaction grain).
- `overall_churn_rate` — churn predictions labelled `Will Churn` ÷ churn
  predictions (None when the run scored none).
- `fraud_count` — fraud predictions labelled `Fraud`.
- `avg_qoe_by_region` — AVG(qoe score) grouped by the customer's region
  (one-row-per-customer join, region name ascending); `worst_region` —
  lowest average, ties by region name.
- `revenue_at_risk` — Σ `dollar_weight` over churn positives;
  `total_revenue_scored` — Σ over all scored customers.
- A completed run with zero predictions reports zero counts, `None` rates
  and sums, and an empty region list (the all-`None` shape is reserved for
  "no completed run exists").

## Structured filters

```python
from data import CustomerFilters, parse_customer_filters
```

`CustomerFilters` carries the frozen four keys (`customer_ids`, `region`,
`plan_type`, `churn_label`). `churn_label` uses latest-cycle semantics (the
customer's LATEST billing-cycle row carries that label). Build filters from
untrusted input (tool arguments, query parameters) with
`parse_customer_filters(mapping)` — it raises the application
`ValidationError` naming the offending key; unknown keys never reach SQL.
Every compiled filter is a parameterized ORM expression; there is no raw or
LLM-generated SQL anywhere in this package.

## Migrations

- `make db-upgrade` (repo root) — `uv run --package data python -m
  data.migrate`: bounded wait for database readiness (60s), then
  `alembic upgrade head` through this package's chain. Exits non-zero on
  missing configuration (2), unreachable database (1) or migration error
  (1); never hangs, never applies DDL at request time.
- The chain lives at `packages/data/alembic` (head `001`); parity between
  the ORM models, `contracts/schema.sql` and the chain is asserted by
  `uv run pytest packages/data/tests/test_schema_parity.py`.
- Operational note: the chain is located relative to the installed package
  (`packages/data/alembic`), which exists in any image that installed the
  workspace with `uv sync` (members are editable). `data.migrate` fails
  loudly if it cannot find it.

## Verification

`uv run pytest packages/data/tests/` — parity (ORM ↔ schema.sql ↔ chain,
autogenerate empty diff on a scratch database), filters, config/startup,
service behaviour (chunking with a query counter, latest-cycle fetch,
aggregates, persistence round-trips, closed-session access, bounded health
probe) and the fake-vs-provider conformance battery. No live PostgreSQL is
required and nothing skips.

## Loader seam (sanctioned internal consumer)

`packages/datagen` (the seed-Job generator) is the one sanctioned consumer
of this package's ORM layer beyond the public service API: its bulk loader
imports `data.models` (`Customer`, `Transaction`, `SeedMarker`) and the
models' shared `Base` to write the single-transaction reload (COPY on
PostgreSQL, chunked Core inserts elsewhere) and to read/write the seed
marker. The seam is deliberate — the store-schema contract forbids raw SQL
strings, so the loader targets the schema through the owning package's
table definitions. It is import-only: datagen never mutates the models,
and every other consumer still goes through the `DataService` protocol and
the shipped fake.
