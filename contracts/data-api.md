# Data Access API — `contracts/data-api.md`

**Owner:** data-fetch-tool (`packages/data`)
**Consumers:** prediction-tools (`packages/predictions`), backend (`packages/api`)
**Change policy:** owner-only. A consumer needing a change returns to the main
agent; a breaking change to this surface is a contract amendment.

`packages/data` owns the entire application schema (see `contracts/schema.sql`),
the single Alembic chain, and this public data API. The backend and the
prediction tools consume the package **through this public API and the shipped
fake only** — ORM model classes never appear in the public API, and no other
package writes SQL.

## Guarantees (data-api contract)

- **Side effects:** Fetches and metric aggregates are read-only. Scoring
  persistence writes `scoring_runs`/`predictions` with progress; chat
  persistence appends `chat_sessions`/`chat_messages`. All writes are
  idempotent per run id / message id.
- **Errors:** Unknown field or filter names raise a validation error (never a
  raw `AttributeError` and never generated SQL); database unavailability
  surfaces as a bounded health-check failure.
- **Timeouts / retries:** Statement/pool timeouts from `DB_*` settings; batch
  fetches are chunked (no unbounded selects, no oversized `IN` clauses); no
  client-side retries — callers decide.
- **Ordering:** Batch fetches preserve input ID order and return every row
  exactly once; the `fetch_customer_data` agent-tool view returns a compact
  reference (result_id, status, row count, summary fields) with a row cap and
  truncation marker; churn features are fetched as an explicit
  latest-cycle-per-customer projection (the row with the max
  `BillingCycleStart` per `CustomerID` — the PRD's churn-scoring rule).
- **Versioning:** The public surface is versioned through `packages/data`'s
  API.md and this contract; a breaking change is a contract amendment.

## 1. Settings, engine, and migration gating

```python
# packages/data public API (src/data/__init__.py re-exports)
class DatabaseSettings(pydantic_settings.BaseSettings): ...
def get_db() -> AsyncIterator[AsyncSession]: ...          # FastAPI dependency
class DatabaseManager:
    async def wait_for_migration(
        self, expected_version: str, timeout: float
    ) -> None: ...                                        # raises on timeout/mismatch
```

- `DatabaseSettings` reads `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`,
  `POSTGRES_USER`, `POSTGRES_PASSWORD` (required — missing variables fail at
  startup with an error naming the variable, never at import) plus the `DB_*`
  pool knobs (`DB_POOL_SIZE` 8, `DB_MAX_OVERFLOW` 8, `DB_STATEMENT_TIMEOUT`
  60000 ms).
- The DSN is assembled from `POSTGRES_*` in exactly one place (`config.py`) as
  `postgresql+asyncpg://`; the sync variant for Alembic is derived there too.
  No DSN string rewriting anywhere.
- Consumers gate on `EXPECTED_MIGRATION_VERSION` (default `"002"`) via
  `wait_for_migration` before first use: the backend before serving, the
  migration/seed Jobs before their work.
- `health_check()` (below) is bounded — it fails within a timeout against an
  unreachable database rather than hanging.

## 2. Record DTOs (the schema-hiding layer)

All DTOs are Pydantic models returned at the package boundary, fully
materialized before the session closes (no lazy loads, no `MissingGreenlet`).
Field names use the schema's column names verbatim (see `contracts/schema.sql`
for the naming rule: source-verbatim for dataset columns, snake_case for
quickstart-added ones).

```python
class CustomerRecord(BaseModel):
    CustomerID: str                 # opaque source identifier (TEXT)
    BillingCycleStart: datetime.date
    BillingCycleEnd: datetime.date
    PaymentDueDate: datetime.date
    LastInteractionDate: datetime.date
    PaymentStatus: str              # "Paid" | "Partial" | "Unpaid"
    PrimaryIssueType: str           # "" | "Billing" | "Technical" | "Service Quality"
    SupportChannel: str             # "" | "Phone" | "Chat" | "Email"
    TotalBillAmount: float
    Churn: int                      # 0 | 1 (source label)
    latitude: float
    longitude: float
    region: str
    season: str
    weather: str
    plan_type: str
    dollar_weight: float            # mean TotalBillAmount across the customer's cycles
    CallMinutes: float              # churn model features (features.json order)
    DataUsageGB: float
    SMSCount: float
    InternetSessions: float
    LateFee: float
    DiscountsApplied: float
    SupportInteractionCount: float
    ResolutionTimeMinutes: float
    SatisfactionScore: float
    EscalationFlag: float           # 0.0 | 1.0

class TransactionRecord(BaseModel):
    id: int                         # the transaction reference (BIGINT identity)
    customer_id: str
    Call_Duration: float
    Data_Usage: float
    Sms_Count: int
    Roaming_Indicator: int          # 0 | 1
    MobileWallet_Use: int           # 0 | 1
    Cost: float
    Personal_Pin_Used: int
    Cellular_Location_Distance: float
    Avg_Call_Duration: float
    Avg_Data_Usage: float
    Avg_Cost: float
    Plan_Type: str                  # "postpaid" | "prepaid"
    Fraud: int                      # 0 | 1 (source label)

class ChurnFeaturesRecord(BaseModel):
    """Latest-cycle-per-customer row: max BillingCycleStart per CustomerID,
    ties broken by lowest surrogate id. Exactly one row per requested customer
    that exists; requested-but-missing customers are simply absent."""
    CustomerID: str
    BillingCycleStart: datetime.date
    PaymentStatus: str
    PrimaryIssueType: str
    SupportChannel: str
    TotalBillAmount: float
    CallMinutes: float              # the churn model's remaining features
    DataUsageGB: float
    SMSCount: float
    InternetSessions: float
    LateFee: float
    DiscountsApplied: float
    SupportInteractionCount: float
    ResolutionTimeMinutes: float
    SatisfactionScore: float
    EscalationFlag: float           # 0.0 | 1.0

class CustomerLocationRecord(BaseModel):
    """Per-customer QoE inputs for predict_qoe."""
    CustomerID: str
    latitude: float
    longitude: float
    season: str
    weather: str
    region: str

class RegionQoe(BaseModel):
    region: str
    avg_qoe: float
    customers_scored: int

class MetricsSummary(BaseModel):
    """Mirrors the api-http MetricsSummary component schema field-for-field.
    Computed SQL-side (func.count/sum/avg + group_by) from the latest
    COMPLETED scoring run; when no completed run exists every metric field is
    None (run_id None)."""
    run_id: UUID | None
    generated_at: datetime.datetime
    customers_scored: int | None
    transactions_scored: int | None
    overall_churn_rate: float | None   # share predicted Will Churn
    fraud_count: int | None            # transactions predicted Fraud
    avg_qoe_by_region: list[RegionQoe] | None  # region name ascending
    worst_region: str | None           # lowest avg QoE; ties by region name asc
    revenue_at_risk: float | None      # sum dollar_weight over churn positives
    total_revenue_scored: float | None # sum dollar_weight over all scored

ScoringStatus = Literal["pending", "processing", "completed", "failed"]

class ScoringRunRecord(BaseModel):
    """Mirrors the api-http ScoringRunDetail component schema field-for-field."""
    run_id: UUID
    status: ScoringStatus
    created_at: datetime.datetime
    started_at: datetime.datetime | None
    finished_at: datetime.datetime | None
    total_customers: int
    processed_customers: int
    failed_customers: int
    error: str | None

class PredictionWrite(BaseModel):
    """One persisted prediction row. transaction_id stays 0 for customer-level
    models (churn, qoe); fraud predictions carry the real transaction id."""
    model: Literal["churn", "fraud", "qoe"]
    customer_id: str
    transaction_id: int = 0
    label: str            # "Will Churn"/"Will Not Churn", "Fraud"/"Non-Fraud", or "QoE"
    score: float          # churn/fraud probability, or the qoe score

class ChatSessionRecord(BaseModel):
    session_id: UUID
    title: str | None
    created_at: datetime.datetime
    updated_at: datetime.datetime

class ChatMessageRecord(BaseModel):
    message_id: UUID
    session_id: UUID
    position: int               # 1-based, monotonic per session
    role: Literal["user", "assistant", "tool"]
    content: str
    tool_name: str | None
    created_at: datetime.datetime

class ChatMessageWrite(BaseModel):
    role: Literal["user", "assistant", "tool"]
    content: str
    tool_name: str | None = None
```

## 3. The `DataService` Protocol

The provider (real service over SQLAlchemy 2 async) and the shipped in-memory
fake both satisfy this Protocol. Service methods take an injected
`AsyncSession` and never create/commit/close their own session; callers
(`get_db()` request paths, direct `async with SessionLocal()` scoring-worker
contexts) own the transaction.

```python
class DataService(Protocol):
    # -- health -------------------------------------------------------------
    async def health_check(self) -> bool:
        """SELECT 1 via engine.begin(), bounded by the statement timeout.
        Returns False (never hangs) when the database is unreachable."""

    # -- fetches (read-only, chunked, order-preserving) ----------------------
    async def fetch_customers(
        self, customer_ids: Sequence[str], fields: Sequence[str] | None = None
    ) -> list[CustomerRecord]:
        """ALL billing-cycle rows of the given customers (the customers table
        is cycle-grain). Rows ordered by input ID order, then BillingCycleStart
        ascending; every matching row exactly once; unknown IDs simply absent.
        `fields` projects onto the whitelisted CustomerRecord field names."""

    async def search_customers(
        self, filters: CustomerFilters, fields: Sequence[str] | None = None,
        limit: int | None = None
    ) -> list[CustomerRecord]:
        """Structured-filter fetch (same row/order semantics). `limit` caps
        rows (SQL LIMIT), applied after ordering by CustomerID, BillingCycleStart."""

    async def fetch_transactions(
        self, transaction_ids: Sequence[int], fields: Sequence[str] | None = None
    ) -> list[TransactionRecord]:
        """Rows ordered by input ID order; every matching row exactly once;
        unknown IDs simply absent (the consumer aligns by id)."""

    async def fetch_transactions_by_customer(
        self, customer_ids: Sequence[str], fields: Sequence[str] | None = None
    ) -> list[TransactionRecord]:
        """All transactions of the given customers, ordered by input customer
        order, then transaction id ascending."""

    async def fetch_churn_features(
        self, customer_ids: Sequence[str]
    ) -> list[ChurnFeaturesRecord]:
        """Latest-cycle-per-customer projection: the row with the max
        BillingCycleStart per CustomerID (tie-break: lowest surrogate id).
        Exactly one row per requested customer that exists."""

    async def fetch_customer_locations(
        self, customer_ids: Sequence[str]
    ) -> list[CustomerLocationRecord]:
        """Per-customer QoE inputs in input ID order; absent customers omitted."""

    # -- dashboard metrics (SQL-side aggregates) ------------------------------
    async def get_metrics_summary(self) -> MetricsSummary: ...

    # -- scoring persistence (idempotent per run id) ---------------------------
    async def create_scoring_run(self) -> ScoringRunRecord: ...
    async def update_scoring_run(
        self, run_id: UUID, *, status: ScoringStatus | None = None,
        total_customers: int | None = None, processed_customers: int | None = None,
        failed_customers: int | None = None, error: str | None = None,
        finished: bool = False
    ) -> ScoringRunRecord:
        """Partial update of persisted run state/progress; survives restarts."""

    async def get_scoring_run(self, run_id: UUID) -> ScoringRunRecord | None: ...
    async def list_scoring_runs(self) -> list[ScoringRunRecord]:
        """Most recent first (created_at descending)."""

    async def record_predictions(
        self, run_id: UUID, predictions: Sequence[PredictionWrite]
    ) -> int:
        """Upsert keyed by (run_id, model, customer_id, transaction_id):
        re-writing the same key replaces the row, never duplicates. Returns
        the number of rows written."""

    # -- chat persistence (append-only, idempotent per message id) -------------
    async def create_chat_session(self) -> ChatSessionRecord: ...
    async def get_chat_session(self, session_id: UUID) -> ChatSessionRecord | None: ...
    async def list_chat_sessions(self) -> list[ChatSessionRecord]:
        """Most recent first (created_at descending)."""

    async def append_chat_messages(
        self, session_id: UUID, messages: Sequence[ChatMessageWrite]
    ) -> list[ChatMessageRecord]:
        """Appends in list order; positions assigned 1-based monotonic per
        session; returns the persisted records with their server-assigned
        message ids. Raises NotFoundError from packages/common.errors — a type
        distinct from the validation-error types — when the session does not
        exist, so the backend maps it to 404 NOT_FOUND (get_chat_session
        returns None instead; only the appending write raises)."""

    async def list_chat_messages(self, session_id: UUID) -> list[ChatMessageRecord]:
        """Append order (position ascending)."""
```

### Structured filters (whitelisted)

```python
class CustomerFilters(BaseModel):
    customer_ids: list[str] | None = None
    region: str | None = None
    plan_type: str | None = None
    churn_label: int | None = None   # 0 | 1, latest-cycle semantics:
                                     # matches customers whose LATEST billing
                                     # cycle row carries that label
```

These four keys are the frozen filter set (parameterized ORM where-clauses
only — never raw SQL, never LLM-generated SQL). Additional curated filters are
implementation freedom, provided every filter is a parameterized ORM expression
and unknown filter names raise a validation error. `fields` arguments resolve
against the whitelisted record field names; an unknown field or filter name
raises a validation error from `packages/common.errors` — never an
`AttributeError`, never generated SQL.

## 4. Chunking and batching

- Batch fetches chunk ID lists into bounded `IN (...)` queries (chunk size is
  implementation-owned; the spec's query-count acceptance test asserts exactly
  `ceil(N / chunk_size)` SELECTs for N ids).
- No unbounded selects: full-table access always flows through `limit` or the
  scoring runner's customer-batch iteration.
- Aggregates are SQL-side (`func.count/sum/avg` + `group_by`), never
  client-side pandas.

## 5. The `fetch_customer_data` agent-tool view

The backend builds the agent-facing `fetch_customer_data` tool over
`fetch_customers` / `search_customers` / `fetch_transactions_by_customer` /
`fetch_transactions`. Its I/O shape is frozen here so the backend tool layer
and the data package do not diverge.

**Tool arguments** (Pydantic model exported to OpenAI function format by the
backend; all fields optional, at least one selector must be present — the
backend validates and returns a `role: tool` error result otherwise):

```json
{
  "customer_ids": ["CUST-100234"],
  "region": "CC",
  "plan_type": "postpaid",
  "churn_label": 1,
  "table": "customers",
  "fields": ["CustomerID", "region", "dollar_weight"]
}
```

- `table`: `"customers"` (default) or `"transactions"`. `transactions` requires
  `customer_ids` (or region/plan_type selectors applied to the customers, then
  their transactions fetched).
- `fields`: optional projection onto the whitelisted record field names.

**Compact result** (what the LLM receives — the lightweight-reference
protocol; the full row set never flows to the LLM):

```json
{
  "result_id": "b3f0c9e2-41a7-4d58-8e6b-0f2a9c7d5e13",
  "status": "ok",
  "table": "customers",
  "row_count": 4231,
  "truncated": true,
  "preview": [ { "CustomerID": "CUST-100234", "region": "CC", "dollar_weight": 61.4 } ],
  "message": "[Result truncated due to size] 4231 rows matched, showing the first 10; the full payload is retrievable by result_id."
}
```

- Row cap: `TOOL_RESULT_MAX_ROWS` (default 5000) applied as a SQL LIMIT; when
  the cap binds, `truncated` is true and the `message` carries the exact
  marker `[Result truncated due to size]`.
- `preview`: at most 10 rows of the requested fields.
- The full payload is retrievable by `result_id` from the backend's bounded,
  TTL'd, in-process store, with graceful re-fetch (running the tool again) on
  a miss or after a restart — a reference is never *required* across restarts.
- Fetch **validation** failures inside a chat turn (unknown field or filter
  names) become `role: tool` error results (see `contracts/errors.md` §5),
  never exceptions through the loop; database **availability** failures follow
  `contracts/errors.md` §4 (the api-http 503 `UPSTREAM_UNAVAILABLE` envelope).

`plan_type` seam: `customers.plan_type` is the denormalized per-customer
constant and equals that customer's transactions' per-customer-constant
`"Plan_Type"` (the data generator enforces the equality) — filtering customers
by `plan_type` and filtering their transactions by `"Plan_Type"` select the
same population, so fraud analyses slice consistently.

## 6. The shipped fake

`packages/data` ships an in-memory fake satisfying the same `DataService`
Protocol. `packages/predictions` and `packages/api` run their suites against
the fake (a Protocol conformance test in each consumer package), so no
consumer test requires a live PostgreSQL.

## 7. Verification

- **Provider:** `uv run pytest packages/data/tests/` — parity (ORM ↔
  `contracts/schema.sql` ↔ alembic head), filters, latest-cycle fetch,
  aggregates, persistence, chunking.
- **Consumers:** `packages/predictions` and `packages/api` suites run against
  the shipped fake (Protocol conformance test in each consumer).
