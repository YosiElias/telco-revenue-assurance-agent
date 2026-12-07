# Error Contract — `contracts/errors.md`

**Owner:** backend (packages/api) — the envelope is the backend's to emit.
**Consumers:** frontend (packages/ui), prediction-tools (packages/predictions),
data-fetch-tool (packages/data).
**Change policy:** owner-only. A consumer needing a change returns to the main
agent.

This file covers what the OpenAPI document expresses poorly and what component
subagents diverge on most: the exact envelope, the code table, the mapping of
upstream failures, the rule for unexpected errors, and the in-process tool
error conventions. Every HTTP error response in `contracts/openapi.yaml`
references a code from the table below, and every code in the table is reachable
from a documented failure.

## 1. The envelope

Every error response — from every endpoint, for every status code — is exactly
this JSON shape:

```json
{
  "code": "UPSTREAM_UNAVAILABLE",
  "message": "OGX unavailable",
  "details": [
    { "field": "ogx", "message": "connection refused" }
  ]
}
```

| Field | Type | Rules |
|---|---|---|
| `code` | string | One of the four codes in the table below. Stable, machine-readable, never a Python exception class name. |
| `message` | string | Human-readable summary. For `INTERNAL_ERROR` a fixed generic message (see §3). Never a traceback, never a stack frame, never raw upstream response text. |
| `details` | array of `{field, message}` or `null` | Structured specifics: validation field errors for `VALIDATION_ERROR` (one entry per failing field, `field` = request field name), or the failing dependency for `UPSTREAM_UNAVAILABLE` (`field` = `database` \| `ogx` \| `churn-model` \| `fraud-model` \| `qoe-model`). `null` when not applicable. |

There is no 200-with-error-body anywhere: a failed operation is an error status
with this envelope, never a 200 carrying an error field.

## 2. Error-code table

| Code | HTTP | When it is raised | Client may retry? |
|---|---|---|---|
| `VALIDATION_ERROR` | 400 | A request body, path, or query parameter fails schema or semantic validation — e.g. chat `content` empty or longer than 8000 characters, or a `run_id`/`session_id` that is not a UUID. | No. Fix the request. |
| `NOT_FOUND` | 404 | A referenced resource does not exist — unknown `run_id` on scoring-run endpoints, unknown `session_id` on chat endpoints. | No. |
| `UPSTREAM_UNAVAILABLE` | 503 | A dependency is unreachable or timed out: OGX (agent loop), a model endpoint (churn/fraud/QoE predictor), or the database. Includes the bounded health check on `GET /api/v1/health` failing. | Yes — the only retryable code. Retry with exponential backoff and a cap; the outage is transient by definition. |
| `INTERNAL_ERROR` | 500 | Any unexpected server-side failure not classified above. | No. |

**Client retry rule:** clients (the UI, the nginx proxy path, tests) retry only
responses whose envelope carries `UPSTREAM_UNAVAILABLE` (HTTP 503), with backoff.
Never retry 4xx; never retry by status code alone without checking the envelope.

## 3. Rule for unexpected errors

Any exception that reaches the request boundary unclassified becomes:

- HTTP 500, envelope `{ "code": "INTERNAL_ERROR", "message": "Unexpected server error", "details": null }`.
- The full traceback, the request context, and a server-generated correlation
  id are logged server-side (structured logging).
- What must **never** reach the client: tracebacks, stack frames, SQL text,
  upstream response bodies, internal hostnames, file paths, environment values.
- A 500 is never retried by clients; it is a bug signal, not a load signal.

## 4. Upstream failure mapping (backend)

The backend is the only HTTP-facing component; it maps three upstream failure
classes onto the envelope so the frontend never sees the raw cause:

| Upstream | Failure mode | Mapped to |
|---|---|---|
| OGX (`ogx-agent-api`) | Connection refused / read timeout after `LLM_TIMEOUT_SECONDS` / 5xx from `chat.completions` | 503 `UPSTREAM_UNAVAILABLE`, `details[0].field = "ogx"`. Model-not-found 404s are **not** surfaced — the backend retries the model-ID candidates first (see `contracts/ogx-agent-api.md`); only candidate exhaustion becomes a 500 (configuration error, not availability). |
| Model endpoints (`churn-inference`, `fraud-inference`, `qoe-inference`) | Unreachable predictor, timeout at `PREDICTION_TIMEOUT_SECONDS`, or an unexpected non-200 inference response (any non-200 other than the QoE endpoint's defined 400 `UNSEEN_CATEGORY_VALUE`, which is per-item error data — a data-generation vocabulary bug, not an availability problem) | 503 `UPSTREAM_UNAVAILABLE`, `details[0].field = "churn-model"` \| `"fraud-model"` \| `"qoe-model"`. In a chat turn the turn fails with this 503; during a scoring run these surface as per-record errors inside the run (failed_customers), not as an HTTP error — the trigger already returned 202. |
| Database (`data-api`, `store-schema`) | Connection failure, bounded health-check failure, statement timeout | 503 `UPSTREAM_UNAVAILABLE`, `details[0].field = "database"`. |

A tool failure inside a chat turn is **not** an HTTP error when it is a
dispatch/validation failure (malformed arguments, unknown tool, argument
validation) or a per-item data failure carried in batch error slots: the loop
converts it to a `role: tool` error result so the model can recover, and the
turn still returns 200 (see §5). The 503 path is for when the loop itself
cannot run (OGX down), a model endpoint is unreachable, or persistence cannot
complete (database down).

## 5. In-process tool error conventions (data, not exceptions)

Tool failures never propagate as exceptions through the agent loop or between
packages. They become data:

- **Agent-loop tool errors** (backend): malformed JSON arguments, an unknown
  tool name, or an argument/validation failure inside tool execution produce a
  `role: "tool"` message whose content is a JSON object `{"error": "<summary>"}`
  (plus `tool_call_id` and `name`), appended to the message list so the model
  can recover; the turn continues and still produces a final answer. These are
  dispatch/validation failures — **not** model-endpoint availability failures,
  which map to 503 per §4.
- **Batch prediction error slots** (prediction-tools): every batch tool returns
  an output list whose length equals the input list, position-aligned, with
  per-item `status: "error"` and an `error` summary string in the failing slots
  (see `contracts/prediction-tools-api.md`). Never dropped items, never
  early-return mismatches. Error slots carry per-item data failures (an unknown
  customer/transaction id, or the QoE endpoint's defined 400
  `UNSEEN_CATEGORY_VALUE`); endpoint availability failures are not error slots
  — they fail the tool call and map per §4.
- **Unknown field/filter names** (data-fetch-tool): raise a validation error
  type from `packages/common.errors` — never a raw `AttributeError`, never
  LLM-generated or f-string SQL (see `contracts/data-api.md`).

## 6. Versioning

The envelope and the four codes are part of the `api-http` contract: adding a
code or a `details` entry shape is a contract amendment through the main agent;
a breaking change to the envelope requires the `/api/v2` prefix per the
api-http versioning guarantee.
