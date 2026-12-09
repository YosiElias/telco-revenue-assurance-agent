# Prediction Tools API — `contracts/prediction-tools-api.md`

**Owner:** prediction-tools (`packages/predictions`)
**Consumers:** backend (`packages/api`)
**Change policy:** owner-only. A consumer needing a change returns to the main
agent. Tool names (`predict_churn`, `predict_fraud`, `predict_qoe`) and their
arg/result schemas are frozen; any change is a contract amendment, never a
silent implementation detail.

Three tool wrappers hide the serving protocols (KServe V2 for churn/fraud,
Flask `/predict` for QoE — see `contracts/churn-inference.json`,
`contracts/fraud-inference.json`, `contracts/qoe-inference.json`) and the data
schema behind frozen domain I/O. Feature names, endpoint URLs, and wire formats
never appear in a tool signature; swapping a serving backend changes only the
private transport helper inside this package, never a signature or agent code.

## Guarantees (prediction-tools-api contract)

- **Side effects:** Predictions are read-only w.r.t. the store; cache writes
  are in-process only. The package owns shared httpx client lifecycle driven
  by the backend lifespan.
- **Errors:** Unreachable model endpoints fail loudly (UPSTREAM_UNAVAILABLE
  semantics; no in-process model fallback); per-item batch failures return
  in-place error slots — output length always equals input length, positions
  aligned.
- **Timeouts / retries:** `PREDICTION_TIMEOUT_SECONDS` per request (default
  30s); no automatic retries — the cache absorbs repeats.
- **Ordering:** Batch results are order-preserving and position-aligned with
  the input list.
- **Versioning:** Tool names and arg/result schemas are frozen (this file); a
  breaking change is a contract amendment.

## 1. Tool result models (Pydantic)

```python
ChurnLabel = Literal["Will Churn", "Will Not Churn"]
FraudLabel = Literal["Fraud", "Non-Fraud"]
ToolStatus = Literal["ok", "error"]

class ChurnPrediction(BaseModel):
    customer_id: str
    status: ToolStatus
    label: ChurnLabel | None        # None iff status == "error"
    churn_probability: float | None # P(churn), [0, 1]; None iff error
    error: str | None               # summary when status == "error"

class FraudPrediction(BaseModel):
    transaction_id: int
    customer_id: str
    status: ToolStatus
    label: FraudLabel | None        # None iff status == "error"
    fraud_probability: float | None # P(fraud), [0, 1]; None iff error
    error: str | None

class QoePrediction(BaseModel):
    customer_id: str
    status: ToolStatus
    qoe: float | None               # None iff error
    satellites: int | None
    download: float | None          # key-for-key with the Flask schema
    upload: float | None
    latency: float | None
    error: str | None
```

Label rule: a positive-class probability >= 0.5 maps to the positive label
("Will Churn" / "Fraud"), below 0.5 to the negative label. The fraud label
mapping is the source experiment's: 1 -> "Fraud", 0 -> "Non-Fraud".

## 2. Tool signatures (frozen)

```python
async def predict_churn(customer_ids: list[str]) -> list[ChurnPrediction]:
    """Per-customer churn prediction on the latest billing cycle.
    Input: customer IDs. Output: position-aligned with the input list; one
    ChurnPrediction per input customer id, in input order; unknown customers
    and endpoint failures occupy in-place error slots."""

async def predict_fraud(transaction_ids: list[int]) -> list[FraudPrediction]:
    """Per-transaction fraud prediction. Input: transaction ids (the
    transactions table's BIGINT identity, as returned by data-api). Output:
    position-aligned with the input list; one FraudPrediction per input
    transaction id, in input order."""

async def predict_qoe(customer_ids: list[str]) -> list[QoePrediction]:
    """Per-customer QoE prediction at the customer's location (one Flask
    /predict request per location — the QoE endpoint takes exactly one
    location per request). Output: position-aligned with the input list."""
```

**Batch semantics (all three tools):**

- Output length **always equals** input length; positions aligned with the
  input list — never dropped items, never early-return mismatches.
- Inputs are chunked at `MAX_BATCH_SIZE = 256` items (a package constant);
  chunking is invisible to the caller.
- Per-item data failures — an unknown customer or transaction id (no row in
  the store), or the QoE endpoint's defined 400 `UNSEEN_CATEGORY_VALUE` —
  produce an in-place error slot (`status: "error"`, `error` summary) — never
  an exception, never a shortened list.
- Availability failures are not error slots: an unreachable or timed-out model
  endpoint, or an unexpected non-200 inference response, fails the whole tool
  call loudly (see §7) — the backend maps that failure to the api-http 503
  `UPSTREAM_UNAVAILABLE` envelope in a chat turn and to per-record errors
  (`failed_customers`) in a scoring run.

## 3. Client lifecycle (backend lifespan drives it)

```python
async def start_prediction_clients() -> None: ...
async def stop_prediction_clients() -> None: ...
```

- Exactly one shared `httpx.AsyncClient` per model backend (churn, fraud, qoe),
  each with the explicit `PREDICTION_TIMEOUT_SECONDS` timeout — never a client
  per call, never httpx's implicit 5s default.
- The backend lifespan calls `start_prediction_clients()` on startup and
  `stop_prediction_clients()` on shutdown, ordered after the data engine starts
  and before it stops (reverse order on shutdown). Calling a tool before
  `start_prediction_clients()` raises `RuntimeError` (tests use the fake or
  start the runtime).

## 4. Settings (validated at startup, never at import)

| Env var | Example | Meaning |
|---|---|---|
| `CHURN_INFERENCE_URL` | `http://churn-lgbm-predictor:80` | Churn predictor base URL (RawDeployment predictor Service) |
| `FRAUD_INFERENCE_URL` | `http://fraud-rf-predictor:80` | Fraud predictor base URL |
| `QOE_INFERENCE_URL` | `http://qoe-starlink-predictor:80` | QoE predictor base URL (Flask ServingRuntime) |
| `PREDICTION_TIMEOUT_SECONDS` | `30` | Per-request timeout for model endpoint calls |
| `PREDICTION_CACHE_TTL_SECONDS` | `3600` | Cache entry TTL |
| `PREDICTION_CACHE_MAX_ENTRIES` | `10000` | Bounded LRU size |
| `MODEL_SERVING_VERSION` | `1` | Serving/model version token in the cache key; a bump (Helm values change rolls the backend) invalidates cached predictions after a retrain |

Import succeeds with these unset; validation raises at startup with an error
naming the missing variable — never a `None`-URL failure at first prediction.

## 5. Cache contract (behind the tool interface)

- Keyed by `(tool name, canonical serialization of the single-item input,
  MODEL_SERVING_VERSION)` — deterministic, covering all tool arguments, and
  including the tool name so models never cross-contaminate.
- TTL (`PREDICTION_CACHE_TTL_SECONDS`) plus a bound
  (`PREDICTION_CACHE_MAX_ENTRIES`); reads are non-destructive.
- Lookups are per item: a fully cached input list performs **zero** data-fetch
  calls and **zero** model-endpoint calls; a partial hit fetches features and
  calls the endpoint only for the misses (batched into one request per chunk).
- A TTL expiry, a bound eviction, or a `MODEL_SERVING_VERSION` bump makes the
  next call hit the model endpoint again — never a stale prediction after a
  retrain.
- The cache is in-process (v1 is single-replica) and invisible to callers: no
  cache type, key, or invalidation hook appears in any signature. The backend's
  agent layer must have no cache imports or cache keys (architecture test).

## 6. Preprocessing (carried verbatim from the Telco-AIX experiments)

All preprocessing lives inside this package; the backend and the agent see only
the domain I/O above.

**`predict_churn`** — fetch latest-cycle features via data-api
(`fetch_churn_features`), then apply the source experiment's preprocessing
exactly:

- The artifact's 14 features, in `features.json` order: `CallMinutes`,
  `DataUsageGB`, `SMSCount`, `InternetSessions`, `TotalBillAmount`,
  `PaymentStatus`, `LateFee`, `DiscountsApplied`, `SupportInteractionCount`,
  `PrimaryIssueType`, `ResolutionTimeMinutes`, `SatisfactionScore`,
  `EscalationFlag`, `SupportChannel`. The 11 numerics flow verbatim from the
  extended `ChurnFeaturesRecord`; the store carries every one of them
  (schema revision 002).
- Ordinal maps: `PaymentStatus` {Paid: 0, Partial: 0.5, Unpaid: 1};
  `PrimaryIssueType` {"": 0, Billing: 0.7, Technical: 0.8, Service Quality:
  0.6}; `SupportChannel` {"": 0, Phone: 1, Chat: 0.5, Email: 0.2}.
- Drop `CustomerID` and the four date columns (`BillingCycleStart`,
  `BillingCycleEnd`, `PaymentDueDate`, `LastInteractionDate`).
- Reindex each request row to the serving artifact's `features.json` column
  order with fill value 0 — the row's column set and order must match
  `features.json` exactly.
- Build the V2 request per `contracts/churn-inference.json`; extract
  P(churn) for row i at `outputs[0].data[i*2+1]`.

**`predict_fraud`** — fetch transaction rows via data-api
(`fetch_transactions`), then: `get_dummies(Plan_Type, drop_first=True)` +
reindex to the artifact's `features.json` with fill 0. The artifact's 12
features are the source experiment's post-get_dummies columns
(`Call_Duration` ... `Avg_Cost` plus `Plan_Type_prepaid`); the store carries
the same source-experiment names verbatim (schema revision 002 reverted the
three renames), so the record's fields map 1:1 onto the feature list. The
store's plan vocabulary is {postpaid, prepaid} — exactly the experiment's —
so the dummy comparison sets `Plan_Type_prepaid` = 1 for prepaid rows and 0
for postpaid rows, as trained. The bare estimator scores positionally — the
reindex to the published column order is mandatory before sending (a
permuted row silently mispredicts instead of erroring).
Build the V2 request per `contracts/fraud-inference.json`; P(fraud) for row i
at `outputs[0].data[i*2+1]`.

**`predict_qoe`** — fetch each customer's location via data-api
(`fetch_customer_locations`) and send exactly
`{latitude, longitude, season, weather}` to the Flask `/predict` endpoint per
`contracts/qoe-inference.json`; parse the response key-for-key
(`{qoe, satellites, download, upload, latency}`).

## 7. Error semantics

- Unreachable or failing model endpoints (connection refused, timeout at
  `PREDICTION_TIMEOUT_SECONDS`, or an unexpected non-200 inference response —
  any non-200 other than the QoE endpoint's defined 400
  `UNSEEN_CATEGORY_VALUE`, which is per-item error data signaling a
  data-generation vocabulary bug) fail loudly: no in-process model loading, no
  fallback path, no silent bypass. In a chat turn the backend maps these to
  UPSTREAM_UNAVAILABLE semantics — the api-http 503 envelope with
  `details[0].field` `churn-model` / `fraud-model` / `qoe-model` (see
  `contracts/errors.md` §4); in a scoring run they become per-record errors
  counted in `failed_customers`.
- No automatic retries — the cache absorbs repeated identical inputs.
- V2 endpoints always request the `predict_proba` output (without it the
  runtime returns hard labels) and always extract the positive class at
  `i*2+1` (the flat array is `[P(0), P(1)]` pairs).

## 8. The shipped fake

`packages/predictions` ships in-memory fakes satisfying the same tool
signatures (`FakePredictionTools`), used by the backend's agent-loop and
scoring tests. A Protocol conformance test in `packages/api` pins the fake to
this contract.

## 9. Verification

- **Provider:** `uv run pytest packages/predictions/tests/` — per-tool protocol
  mapping against recorded V2/Flask fixtures, cache behavior, batch semantics
  (`test_churn_tool.py`, `test_fraud_tool.py`, `test_qoe_tool.py`,
  `test_cache.py`, `test_batch.py`).
- **Consumer:** `packages/api` agent-loop tests run against the shipped tool
  fakes.
