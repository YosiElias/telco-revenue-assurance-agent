# packages/predictions — public API

**If a symbol is not in this file, it is private.** The backend imports the
tool functions, the lifecycle hooks, the settings class, and the shipped
fake from here — never from a submodule. This index implements
`contracts/prediction-tools-api.md`; when the two disagree, the contract
wins and this file needs amending.

The three tools hide the serving protocols (KServe V2 for churn/fraud, Flask
`/predict` for QoE) and the data schema behind frozen domain I/O. Feature
names, endpoint URLs, and wire formats never appear in a signature or a
result model; swapping a serving backend changes only this package's private
transport helpers, never a signature or agent code.

```python
from predictions import (
    FakePredictionTools,
    PredictionSettings,
    PredictionTools,
    predict_churn,
    predict_fraud,
    predict_qoe,
    start_prediction_clients,
    stop_prediction_clients,
)
```

## 1. The tool functions (frozen signatures)

The signatures take plain typed lists — there is no per-tool args-schema
object (the contract freezes §2 verbatim):

```python
async def predict_churn(customer_ids: list[str]) -> list[ChurnPrediction]: ...
async def predict_fraud(transaction_ids: list[int]) -> list[FraudPrediction]: ...
async def predict_qoe(customer_ids: list[str]) -> list[QoePrediction]: ...
```

- `predict_churn`: per-customer churn prediction on the latest billing cycle
  (data-api `fetch_churn_features`).
- `predict_fraud`: per-transaction fraud prediction; transaction ids are the
  transactions table's BIGINT identity as returned by data-api
  (`fetch_transactions`).
- `predict_qoe`: per-customer QoE prediction at the customer's location;
  exactly one Flask request per location (`fetch_customer_locations`).

**Batch semantics (all three):** output length **always equals** input
length, position-aligned with the input list, never dropped items. Inputs
are chunked at `MAX_BATCH_SIZE = 256` (exported constant); chunking is
invisible to the caller. Per-item data failures — unknown customer or
transaction ids, or the QoE endpoint's defined 400 `UNSEEN_CATEGORY_VALUE` —
produce in-place error slots (`status="error"`, `error` summary, all value
fields `None`); never an exception, never a shortened list. Availability
failures — unreachable or timed-out model endpoint, unexpected non-200, or
malformed response body — raise `UpstreamUnavailableError` from
`packages/common.errors` with `dependency` `CHURN_MODEL` / `FRAUD_MODEL` /
`QOE_MODEL` (the `churn-model` / `fraud-model` / `qoe-model` 503 fields of
`contracts/errors.md` §4). No automatic retries; the cache absorbs repeats.

Label rule: a positive-class probability `>= 0.5` maps to the positive label
(`"Will Churn"` / `"Fraud"`), below to the negative.

## 2. Result models (Pydantic, on `common.models.BaseModel`)

```python
ChurnLabel = Literal["Will Churn", "Will Not Churn"]
FraudLabel = Literal["Fraud", "Non-Fraud"]
ToolStatus = Literal["ok", "error"]


class ChurnPrediction(BaseModel):
    customer_id: str
    status: ToolStatus
    label: ChurnLabel | None  # None iff status == "error"
    churn_probability: float | None  # P(churn), [0, 1]; None iff error
    error: str | None


class FraudPrediction(BaseModel):
    transaction_id: int
    customer_id: str
    status: ToolStatus
    label: FraudLabel | None  # None iff status == "error"
    fraud_probability: float | None  # P(fraud), [0, 1]; None iff error
    error: str | None


class QoePrediction(BaseModel):
    customer_id: str
    status: ToolStatus
    qoe: float | None  # all value fields None iff error
    satellites: int | None
    download: float | None
    upload: float | None
    latency: float | None
    error: str | None
```

## 3. The `PredictionTools` protocol and the shipped fake

`PredictionTools` (runtime-checkable `Protocol`) is the frozen three-method
surface; the tool functions and `FakePredictionTools` both satisfy it. The
backend's agent-loop and scoring tests run against the fake — no live model
endpoints, no started runtime:

```python
from predictions import FakePredictionTools, PredictionTools

tools: PredictionTools = FakePredictionTools()
tools = FakePredictionTools(
    failing_customer_ids=frozenset({"CUST-999"}),  # optional error slots
    failing_transaction_ids=frozenset({424242}),
)
```

Fake results are deterministic (a stable hash of the input id) and honor the
batch semantics: order-preserving, length-preserving, in-place error slots
for the configured failing ids. Fraud results carry a synthetic
`CUST-<transaction_id>` customer id (the real tool reads it from the store).

## 4. Client lifecycle (the backend lifespan drives it)

```python
async def start_prediction_clients() -> None: ...
async def stop_prediction_clients() -> None: ...
```

- `start_prediction_clients()` validates `PredictionSettings()` (a missing
  variable raises pydantic's `ValidationError` naming it — startup, never
  import, never a `None`-URL failure at first prediction), then builds
  exactly one shared `httpx.AsyncClient` per model backend, each with the
  explicit `PREDICTION_TIMEOUT_SECONDS` timeout via
  `predictions.http.create_model_client` (the single construction seam).
- The backend lifespan calls `start_prediction_clients()` on startup and
  `stop_prediction_clients()` on shutdown, ordered after the data engine
  starts and before it stops. Calling a tool before start raises
  `RuntimeError`; double start raises `RuntimeError`; stop is a safe no-op
  when not started.
- The prediction cache lives for the process lifetime: it survives a client
  restart, and `MODEL_SERVING_VERSION` is part of every key, so a bump
  invalidates prior entries. Its bounds are fixed at first start.

## 5. Settings

`PredictionSettings` (subclass of `common.settings.BaseAppSettings`); every
value is an environment variable rendered from Helm values:

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `CHURN_INFERENCE_URL` | yes | — | churn predictor base URL |
| `FRAUD_INFERENCE_URL` | yes | — | fraud predictor base URL |
| `QOE_INFERENCE_URL` | yes | — | QoE predictor base URL |
| `PREDICTION_TIMEOUT_SECONDS` | no | `30` | per-request model-endpoint timeout (must be > 0) |
| `PREDICTION_CACHE_TTL_SECONDS` | no | `3600` | cache entry TTL |
| `PREDICTION_CACHE_MAX_ENTRIES` | no | `10000` | bounded LRU size (must be >= 1) |
| `MODEL_SERVING_VERSION` | no | `"1"` | serving-version token in every cache key |

## 6. The data-service seam

The tools fetch features through the `DataService` protocol
(`contracts/data-api.md`). By default each fetch opens one session from the
process-wide data manager (`data.get_database_manager()`), so the backend
lifespan only needs to order the data engine start before
`start_prediction_clients()`. A different provider — tests install the
shipped `InMemoryDataService` — goes through:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from data import DataService, InMemoryDataService
from predictions import DataServiceFactory, set_prediction_data_service

fake = InMemoryDataService()


@asynccontextmanager
async def provide() -> AsyncIterator[DataService]:
    yield fake


set_prediction_data_service(provide)  # cleared by stop_prediction_clients()
```

## 7. Cache and preprocessing (inside the package)

The cache is keyed by `(tool name, canonical serialization of the
single-item input, MODEL_SERVING_VERSION)`, TTL'd and bounded, with
non-destructive reads; a warm hit performs zero data-fetch and zero
model-endpoint calls, a partial hit fetches only the misses. No cache type,
key, or invalidation hook appears in any tool signature — the backend's
agent layer must have no cache imports or cache keys (pinned by this
package's architecture test).

Preprocessing is carried verbatim from the Telco-AIX experiments and lives
entirely inside this package: churn ordinal maps (`PaymentStatus`,
`PrimaryIssueType`, `SupportChannel`), dropping `CustomerID` and the four
date columns, fraud `get_dummies(Plan_Type, drop_first=True)`, and the
reindex to each artifact's `features.json` order with fill 0. The
`features.json` lists are runtime artifacts modeled as package constants
pinned to the frozen contracts' published lists
(`predictions.churn.CHURN_FEATURE_NAMES`,
`predictions.fraud.FRAUD_FEATURE_NAMES`); the row builders take the list as
an injectable input, and any change to an artifact's list is a retrain plus
a contract amendment, never an edit.

## 8. Verification

`uv run pytest packages/predictions/tests/` — per-tool protocol mapping
against recorded V2/Flask fixtures from the frozen contracts
(`test_churn_tool.py`, `test_fraud_tool.py`, `test_qoe_tool.py`), cache
behavior including TTL/version/isolation and client-factory instrumentation
(`test_cache.py`), batch semantics (`test_batch.py`), startup validation
(`test_settings.py`), and the architecture scan plus protocol conformance
(`test_architecture.py`). No live model endpoint or PostgreSQL is required
and nothing skips.
