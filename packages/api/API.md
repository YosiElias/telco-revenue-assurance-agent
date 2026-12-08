# packages/api — public API

**If a symbol is not in this file, it is private.** The frontend unit consumes
this package through this index and `contracts/openapi.yaml` (generate
TypeScript types from the contract file, never hand-write them). This index
implements the api-http contract; when the two disagree, the contract wins and
this file needs amending.

The backend owns the agent tool-calling loop against OGX, on-demand scoring
runs with persisted progress, chat sessions, and the dashboard metrics API.
It makes no direct LLM calls beyond the OGX chat-completions client and holds
no auth logic (identity arrives as a forwarded header behind the
platform-layer oauth-proxy).

## Running

```bash
uvicorn api.main:create_app --factory   # settings validated at startup, never at import
```

There is no module-level app instance on purpose: `ApiSettings` is
instantiated inside `create_app`, so a missing required variable fails at
startup with an error naming it.

## Exports

```python
from api import ApiSettings, create_app, create_fake_app, normalize_ogx_base_url
```

### `create_app`

```python
def create_app(
    *,
    settings: ApiSettings | None = None,
    llm_client: LLMBackend | None = None,
    prediction_tools: PredictionTools | None = None,
    service_factory: DataServiceFactory | None = None,
    ogx_probe: OGXHealthProbe | None = None,
    clock: Clock | None = None,
) -> FastAPI
```

The app factory. Every dependency defaults to the real implementation built
from `settings`; inject doubles to test (that is what this package's own
suite and `create_fake_app` do). Providing `service_factory` or
`prediction_tools` switches the corresponding lifespan-managed service to
the injected one; the real app owns exactly the ordered trio — data engine
(migration-gated), prediction httpx clients, scoring worker — stopped in
reverse on shutdown.

The served `/openapi.json` is shape-identical to `contracts/openapi.yaml`
(pinned by `tests/test_openapi_contract.py`): route function names are the
operationIds, the component-schema models live in `api.schemas`, and the
contract's descriptions/examples are attached through the route decorators.

### `create_fake_app`

```python
def create_fake_app(
    *,
    service: InMemoryDataService | None = None,
    llm: LLMBackend | None = None,
    ogx_probe: OGXHealthProbe | None = None,
) -> FastAPI
```

The full API over in-memory doubles for frontend contract tests — no
environment variables, no live dependency, the same OpenAPI document and the
same error envelope:

```python
from fastapi.testclient import TestClient
from api import create_fake_app

with TestClient(create_fake_app()) as client:
    client.get("/api/v1/health")  # 200 ok
    client.post("/api/v1/chat/sessions")  # 201
    client.post("/api/v1/scoring/runs")  # 202 (completes instantly)
```

The shipped doubles in `api.fake`: `FakeLLMBackend` (a scripted
`LLMBackend` whose default script performs one `fetch_customer_data` call
and then answers; pass your own `CompletionResponse` script to steer turns)
and `StaticOGXProbe` (a fixed health answer). The fake app scores an empty
store: metrics return the all-null shape until a run is triggered, and chat
turns answer with no matching customers.

### `ApiSettings`

```python
class ApiSettings(BaseAppSettings)  # from common.settings
```

## Route map (contracts/openapi.yaml)

| Method | Path | operationId | Purpose |
|---|---|---|---|
| GET | `/api/v1/health` | `get_health` | Bounded database + OGX readiness |
| GET | `/api/v1/metrics/summary` | `get_metrics_summary` | Latest completed run's metrics (all null before any run) |
| POST | `/api/v1/scoring/runs` | `create_scoring_run` | Enqueue a full-store run; 202 with `run_id` |
| GET | `/api/v1/scoring/runs` | `list_scoring_runs` | Runs, most recent first |
| GET | `/api/v1/scoring/runs/{run_id}` | `get_scoring_run` | Poll status/progress |
| POST | `/api/v1/chat/sessions` | `create_chat_session` | New session (title derived from the first user message) |
| GET | `/api/v1/chat/sessions` | `list_chat_sessions` | Sessions, most recent first |
| GET | `/api/v1/chat/sessions/{session_id}` | `get_chat_session` | Session with all messages (append order) |
| POST | `/api/v1/chat/sessions/{session_id}/messages` | `send_chat_message` | One synchronous agent turn: answer + tool_events + usage, `truncated` on deadline expiry |

Errors are always the structured envelope (`400 VALIDATION_ERROR`,
`404 NOT_FOUND`, `503 UPSTREAM_UNAVAILABLE`, `500 INTERNAL_ERROR`); there is
no 422 anywhere — request-validation failures are mapped to the 400 envelope.

## Environment

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `OGX_BASE_URL` | yes | — | OGX base URL; `...:8321`, `...:8321/v1` and `...:8321/v1/chat/completions` all normalize to end at `/v1`. The K8s-injected `OGX_PORT` (`tcp://`) form is never read. |
| `OGX_API_KEY` | yes | — | Bearer token for OGX (placeholder `fake` in-cluster) |
| `AGENT_MODEL_ID` | no | `llama-3-1-8b-instruct/meta-llama/Llama-3.1-8B-Instruct` | Candidate 1 of the model-id fallback order; prefixes the pinned candidates |
| `LLM_TIMEOUT_SECONDS` | no | `180` | Per chat.completions call |
| `AGENT_MAX_ITERATIONS` | no | `20` | LLM round trips per turn |
| `SCORING_BATCH_SIZE` | no | `500` | Customers per scoring batch |
| `TOOL_RESULT_MAX_ROWS` | no | `5000` | fetch_customer_data row cap |
| `TOOL_RESULT_MAX_CHARS` | no | `8000` | Per-tool-result truncation bound |
| `AGENT_TURN_DEADLINE_SECONDS` | no | `280` | Server-side turn deadline (inside the 300s client budget) |

## Verification

`uv run pytest packages/api/` — OpenAPI identity against the frozen
contract, the agent loop against a fake OGX speaking the wire contract
(round trip, quirks, bounds, candidates, deadline), scoring-run lifecycle
with restart simulation and metrics, and the tool registry invariants.
