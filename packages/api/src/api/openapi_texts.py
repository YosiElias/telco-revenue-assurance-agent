"""Verbatim texts and examples from ``contracts/openapi.yaml``.

The served OpenAPI document must be shape-identical to the frozen contract
(the identity rules in the contract's ``info.description``). Operation
descriptions and response descriptions/examples live here once and are
referenced from the route decorators, so a change to the contract has exactly
one place to land in this package. Strings are byte-exact copies of the
YAML literal blocks (each ends with the single trailing newline YAML's ``|``
block keeps) — do not rewrap them.
"""

from __future__ import annotations

from api.schemas import JsonValue

INFO_DESCRIPTION = """Hand-authored HTTP contract between the backend (packages/api, owner) and the
analyst dashboard (packages/ui, consumer). Never generated from a running
framework: the backend must conform to this file, and the UI generates its
TypeScript types from it (never hand-written).

Served-document identity (api-http verification): the OpenAPI document served
by packages/api at /openapi.json must be shape-identical to this file
(uv run pytest packages/api/tests/test_openapi_contract.py). The backend
therefore mirrors this file exactly: route function names generate the
operationIds, Pydantic models named after the component schemas carry the
field descriptions, response examples are attached through the route
decorators. Request-validation failures are mapped by a
RequestValidationError handler to 400 VALIDATION_ERROR with the Error
envelope, and FastAPI's auto-generated 422 responses are suppressed from
the served document - there is no 422 anywhere in this contract.

Global guarantees (api-http contract):
  Side effects - GET endpoints are side-effect free. POST /api/v1/scoring/runs
  enqueues exactly one new scoring run per call (re-triggering starts a new
  run; v1 has no partial resume). Chat endpoints append sessions and
  messages. No endpoint mutates customer or transaction data.
  Errors - 400 VALIDATION_ERROR, 404 NOT_FOUND, 503 UPSTREAM_UNAVAILABLE
  (OGX, a model endpoint, or the database unreachable), 500 INTERNAL_ERROR:
  a structured envelope with stable codes; never tracebacks, never
  200-with-error-body.
  Timeouts / retries - the synchronous chat path is bounded by a server-side
  LLM timeout (LLM_TIMEOUT_SECONDS, 180s per chat.completions call) under a
  server-side turn deadline (AGENT_TURN_DEADLINE_SECONDS, 280s) that returns
  a graceful partial response marked truncated inside the 300s client
  budget. Timeout chain: edge Route annotated
  haproxy.router.openshift.io/timeout: 600s, oauth-proxy upstream timeout
  >= 300s, UI nginx /api proxy 300s, browser abort timeout 300s. Clients
  retry only 503 with backoff, never 4xx.
  Ordering - scoring results and metrics are queryable only for runs that
  reached completed; chat messages return in append order per session.
  Versioning - path-prefixed /api/v1; a breaking change requires a new
  prefix.
"""

# -- GET /api/v1/health ---------------------------------------------------------

GET_HEALTH_DESCRIPTION = """Readiness probe reflecting bounded database health and OGX reachability.
Guarantees: side effects - none. Errors - 503 UPSTREAM_UNAVAILABLE when
the database or OGX is unreachable (the check itself is bounded and
never hangs on a dead dependency); 500 INTERNAL_ERROR. Timeouts - each
dependency check is bounded (DB statement timeout; short OGX probe
timeout), so the endpoint answers within seconds. Ordering - n/a.
Versioning - /api/v1 prefix.
"""
GET_HEALTH_200_DESCRIPTION = "All dependency checks passed."
GET_HEALTH_200_EXAMPLE: JsonValue = {
    "status": "ok",
    "checks": [
        {"name": "database", "status": "ok"},
        {"name": "ogx", "status": "ok"},
    ],
}
GET_HEALTH_503_DESCRIPTION = "A dependency check failed (database or OGX unreachable or timed out)."
GET_HEALTH_503_EXAMPLE: JsonValue = {
    "code": "UPSTREAM_UNAVAILABLE",
    "message": "One or more dependency checks failed",
    "details": [{"field": "ogx", "message": "unreachable"}],
}
GET_HEALTH_500_DESCRIPTION = "Unexpected server-side failure."
INTERNAL_ERROR_DESCRIPTION = "Unexpected server-side failure."
INTERNAL_ERROR_EXAMPLE: JsonValue = {
    "code": "INTERNAL_ERROR",
    "message": "Unexpected server error",
    "details": None,
}
DATABASE_UNAVAILABLE_DESCRIPTION = "Database unreachable."
DATABASE_UNAVAILABLE_EXAMPLE: JsonValue = {
    "code": "UPSTREAM_UNAVAILABLE",
    "message": "Database unavailable",
    "details": None,
}

# -- GET /api/v1/metrics/summary ------------------------------------------------

GET_METRICS_SUMMARY_DESCRIPTION = (
    "Dashboard summary metrics computed SQL-side from the latest completed\n"
    "scoring run (churn rate, fraud count, average QoE by region, worst\n"
    "region, dollar-weight aggregates).\n"
    "Guarantees: side effects - none (GET). Errors - 503\n"
    "UPSTREAM_UNAVAILABLE when the database is unreachable; 500\n"
    "INTERNAL_ERROR. Timeouts - bounded by the DB statement timeout; clients\n"
    "retry only 503 with backoff. Ordering - metrics reflect only runs that\n"
    "reached completed; a run in progress never partially appears. When no\n"
    "completed run exists the endpoint returns 200 with run_id null and all\n"
    "metric fields null (the dashboard prompts the analyst to trigger a\n"
    "run). Versioning - /api/v1 prefix.\n"
)
GET_METRICS_SUMMARY_200_DESCRIPTION = (
    "Summary metrics from the latest completed scoring run, or an\n"
    "all-null summary when no run has completed yet.\n"
)
GET_METRICS_SUMMARY_200_EXAMPLE: JsonValue = {
    "run_id": "0e9d7a34-6f2a-4bd8-9c1f-8a2b5c7d1234",
    "generated_at": "2026-12-07T16:41:02Z",
    "customers_scored": 25091,
    "transactions_scored": 998877,
    "overall_churn_rate": 0.264,
    "fraud_count": 5231,
    "avg_qoe_by_region": [
        {"region": "region-07", "avg_qoe": 61.4, "customers_scored": 3412},
        {"region": "region-03", "avg_qoe": 74.8, "customers_scored": 2980},
    ],
    "worst_region": "region-07",
    "revenue_at_risk": 1520340.5,
    "total_revenue_scored": 5762011.25,
}

# -- POST /api/v1/scoring/runs --------------------------------------------------

CREATE_SCORING_RUN_DESCRIPTION = """Trigger an on-demand full-store scoring run.
Guarantees: side effects - enqueues exactly one new scoring run per
call and returns promptly with a machine-readable run_id; the run
executes in a background worker, never inline in the request handler.
Re-triggering starts a new run (v1 has no partial resume; an
interrupted run stays queryable in its last persisted state). Customer
and transaction data is never mutated. Errors - 503
UPSTREAM_UNAVAILABLE when the database is unreachable (the run record
cannot be created); 500 INTERNAL_ERROR. Timeouts - responds in
milliseconds; clients retry only 503 with backoff. Ordering - results
and metrics for this run become queryable only after it reaches
completed. Versioning - /api/v1 prefix.
"""
CREATE_SCORING_RUN_202_DESCRIPTION = "Scoring run enqueued."
CREATE_SCORING_RUN_202_EXAMPLE: JsonValue = {
    "run_id": "0e9d7a34-6f2a-4bd8-9c1f-8a2b5c7d1234",
    "status": "pending",
    "created_at": "2026-12-07T16:38:44Z",
}

# -- GET /api/v1/scoring/runs ---------------------------------------------------

LIST_SCORING_RUNS_DESCRIPTION = """List scoring runs, most recent first (unpaginated; runs are
analyst-triggered and few).
Guarantees: side effects - none (GET). Errors - 503
UPSTREAM_UNAVAILABLE when the database is unreachable; 500
INTERNAL_ERROR. Timeouts - bounded by the DB statement timeout.
Ordering - created_at descending. Versioning - /api/v1 prefix.
"""
LIST_SCORING_RUNS_200_DESCRIPTION = "Scoring runs, most recent first."
LIST_SCORING_RUNS_200_EXAMPLE: JsonValue = [
    {
        "run_id": "0e9d7a34-6f2a-4bd8-9c1f-8a2b5c7d1234",
        "status": "completed",
        "created_at": "2026-12-07T16:38:44Z",
        "finished_at": "2026-12-07T16:52:10Z",
    },
    {
        "run_id": "3a1c88e0-52d7-4f19-b0a3-9c6d2e5f8b11",
        "status": "failed",
        "created_at": "2026-12-06T09:12:03Z",
        "finished_at": "2026-12-06T09:14:55Z",
    },
]

# -- GET /api/v1/scoring/runs/{run_id} -------------------------------------------

GET_SCORING_RUN_DESCRIPTION = """Poll one scoring run's status and progress.
Guarantees: side effects - none (GET). Errors - 404 NOT_FOUND when no
run with this id exists; 503 UPSTREAM_UNAVAILABLE when the database is
unreachable; 500 INTERNAL_ERROR. Timeouts - bounded by the DB
statement timeout; clients retry only 503 with backoff. Ordering -
progress counters are monotonically non-decreasing while a run is
processing; results and metrics are queryable only once status is
completed. Versioning - /api/v1 prefix.
"""
GET_SCORING_RUN_200_DESCRIPTION = "The scoring run's status and progress."
GET_SCORING_RUN_200_EXAMPLE: JsonValue = {
    "run_id": "0e9d7a34-6f2a-4bd8-9c1f-8a2b5c7d1234",
    "status": "processing",
    "created_at": "2026-12-07T16:38:44Z",
    "started_at": "2026-12-07T16:38:45Z",
    "finished_at": None,
    "total_customers": 25091,
    "processed_customers": 14000,
    "failed_customers": 3,
    "error": None,
}
GET_SCORING_RUN_400_DESCRIPTION = "Path parameter failed validation (run_id is not a UUID)."
UUID_VALIDATION_EXAMPLE: JsonValue = {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed",
    "details": [{"field": "run_id", "message": "Input should be a valid UUID"}],
}
GET_SCORING_RUN_404_DESCRIPTION = "No scoring run with this id."
SCORING_RUN_NOT_FOUND_EXAMPLE: JsonValue = {
    "code": "NOT_FOUND",
    "message": "Scoring run not found",
    "details": None,
}

# -- POST /api/v1/chat/sessions -------------------------------------------------

CREATE_CHAT_SESSION_DESCRIPTION = """Create a new chat session.
Guarantees: side effects - appends exactly one chat session; the title
is derived server-side from the first user message (first 80
characters) and is null until then. Errors - 503
UPSTREAM_UNAVAILABLE when the database is unreachable; 500
INTERNAL_ERROR. Timeouts - bounded by the DB statement timeout.
Ordering - n/a. Versioning - /api/v1 prefix.
"""
CREATE_CHAT_SESSION_201_DESCRIPTION = "Chat session created."
CREATE_CHAT_SESSION_201_EXAMPLE: JsonValue = {
    "session_id": "7c2f9a10-31e4-4f0a-b6c9-2d5e8f1a4b7c",
    "title": None,
    "created_at": "2026-12-07T16:44:12Z",
    "updated_at": "2026-12-07T16:44:12Z",
}

# -- GET /api/v1/chat/sessions --------------------------------------------------

LIST_CHAT_SESSIONS_DESCRIPTION = """List chat sessions, most recent first (unpaginated).
Guarantees: side effects - none (GET). Errors - 503
UPSTREAM_UNAVAILABLE when the database is unreachable; 500
INTERNAL_ERROR. Timeouts - bounded by the DB statement timeout.
Ordering - created_at descending. Versioning - /api/v1 prefix.
"""
LIST_CHAT_SESSIONS_200_DESCRIPTION = "Chat sessions, most recent first."
LIST_CHAT_SESSIONS_200_EXAMPLE: JsonValue = [
    {
        "session_id": "7c2f9a10-31e4-4f0a-b6c9-2d5e8f1a4b7c",
        "title": "Why is the churn rate high in region-07?",
        "created_at": "2026-12-07T16:44:12Z",
        "updated_at": "2026-12-07T16:47:58Z",
    }
]

# -- GET /api/v1/chat/sessions/{session_id} --------------------------------------

GET_CHAT_SESSION_DESCRIPTION = """One chat session with its full message list.
Guarantees: side effects - none (GET). Errors - 404 NOT_FOUND when no
session with this id exists; 503 UPSTREAM_UNAVAILABLE when the
database is unreachable; 500 INTERNAL_ERROR. Timeouts - bounded by the
DB statement timeout. Ordering - messages return in append order per
session (position ascending); tool messages appear between the
assistant message that requested them and the final assistant answer.
Versioning - /api/v1 prefix.
"""
GET_CHAT_SESSION_200_DESCRIPTION = "The chat session and its messages in append order."
GET_CHAT_SESSION_200_EXAMPLE: JsonValue = {
    "session": {
        "session_id": "7c2f9a10-31e4-4f0a-b6c9-2d5e8f1a4b7c",
        "title": "Why is the churn rate high in region-07?",
        "created_at": "2026-12-07T16:44:12Z",
        "updated_at": "2026-12-07T16:47:58Z",
    },
    "messages": [
        {
            "message_id": "9a4d2b6e-1c83-4e07-9f2a-5b8c3d1e7a90",
            "session_id": "7c2f9a10-31e4-4f0a-b6c9-2d5e8f1a4b7c",
            "position": 1,
            "role": "user",
            "content": "Why is the churn rate high in region-07?",
            "tool_name": None,
            "created_at": "2026-12-07T16:44:30Z",
        },
        {
            "message_id": "c81f5a30-72d9-4b6e-8a0c-3f5e2d9b4a17",
            "session_id": "7c2f9a10-31e4-4f0a-b6c9-2d5e8f1a4b7c",
            "position": 2,
            "role": "assistant",
            "content": "",
            "tool_name": None,
            "created_at": "2026-12-07T16:44:41Z",
        },
        {
            "message_id": "d06e4b81-19fa-4c25-907b-6a3d2c8f5e44",
            "session_id": "7c2f9a10-31e4-4f0a-b6c9-2d5e8f1a4b7c",
            "position": 3,
            "role": "tool",
            "content": '{"result_id": "b3f0c9e2-41a7-4d58-8e6b-0f2a9c7d5e13", "table": '
            '"customers", "row_count": 4231, "truncated": true}',
            "tool_name": "fetch_customer_data",
            "created_at": "2026-12-07T16:44:42Z",
        },
    ],
}
GET_CHAT_SESSION_400_DESCRIPTION = "Path parameter failed validation (session_id is not a UUID)."
SESSION_UUID_VALIDATION_EXAMPLE: JsonValue = {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed",
    "details": [{"field": "session_id", "message": "Input should be a valid UUID"}],
}
GET_CHAT_SESSION_404_DESCRIPTION = "No chat session with this id."
CHAT_SESSION_NOT_FOUND_EXAMPLE: JsonValue = {
    "code": "NOT_FOUND",
    "message": "Chat session not found",
    "details": None,
}

# -- POST /api/v1/chat/sessions/{session_id}/messages ----------------------------

SEND_CHAT_MESSAGE_DESCRIPTION = (
    "Send one user message and run one synchronous agent turn: the backend\n"
    "drives the OGX tool-calling loop (bounded iterations, server-side turn\n"
    "deadline) and returns the final answer plus the compact tool history.\n"
    "No SSE, no WebSocket - a single JSON POST.\n"
    "Guarantees: side effects - appends exactly one user message plus the\n"
    "turn's assistant/tool messages (idempotent per server-assigned message\n"
    "id; there is no client idempotency key, so re-POSTing the same content\n"
    "starts a new turn). Errors - 400 VALIDATION_ERROR when content is\n"
    "empty or longer than 8000 characters; 404 NOT_FOUND when the session\n"
    "does not exist; 503 UPSTREAM_UNAVAILABLE when OGX (or a model endpoint\n"
    "or the database) is unreachable; 500 INTERNAL_ERROR. Timeouts - LLM\n"
    "calls time out at LLM_TIMEOUT_SECONDS (180s) and the whole turn at\n"
    "AGENT_TURN_DEADLINE_SECONDS (280s); on turn-deadline expiry the\n"
    "endpoint returns 200 with truncated true and a graceful partial answer\n"
    "built from the conversation so far (never a hang past the 300s client\n"
    "budget). Ordering - the turn's messages append after all existing\n"
    "session messages. Versioning - /api/v1 prefix.\n"
)
SEND_CHAT_MESSAGE_200_DESCRIPTION = (
    "The turn completed (fully, or gracefully truncated at the turn\n"
    "deadline with truncated true).\n"
)
SEND_CHAT_MESSAGE_200_EXAMPLE: JsonValue = {
    "session_id": "7c2f9a10-31e4-4f0a-b6c9-2d5e8f1a4b7c",
    "user_message_id": "9a4d2b6e-1c83-4e07-9f2a-5b8c3d1e7a90",
    "assistant_message_id": "e5b7c3f1-8a2d-4e64-b9f0-1c3a5d7e9b24",
    "answer": "In region-07, 41% of fraud-flagged customers are also predicted to churn...",
    "truncated": False,
    "tool_events": [
        {
            "tool_name": "fetch_customer_data",
            "arguments": {"region": "region-07", "table": "transactions"},
            "status": "ok",
            "duration_ms": 214,
            "error": None,
            "result": {
                "result_id": "b3f0c9e2-41a7-4d58-8e6b-0f2a9c7d5e13",
                "table": "transactions",
                "row_count": 8542,
                "truncated": True,
            },
        },
        {
            "tool_name": "predict_churn",
            "arguments": {"customer_ids": ["CUST-100234", "CUST-100871"]},
            "status": "ok",
            "duration_ms": 1837,
            "error": None,
            "result": {"scored": 2, "churned": 1},
        },
    ],
    "usage": {
        "prompt_tokens": 3120,
        "completion_tokens": 445,
        "total_tokens": 3565,
        "llm_calls": 3,
    },
    "created_at": "2026-12-07T16:47:58Z",
}
SEND_CHAT_MESSAGE_400_DESCRIPTION = "Request body failed validation (empty or oversized content)."
CONTENT_VALIDATION_EXAMPLE: JsonValue = {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed",
    "details": [{"field": "content", "message": "String should have at most 8000 characters"}],
}
SEND_CHAT_MESSAGE_503_DESCRIPTION = "OGX, a model endpoint, or the database unreachable."
OGX_UNAVAILABLE_EXAMPLE: JsonValue = {
    "code": "UPSTREAM_UNAVAILABLE",
    "message": "OGX unavailable",
    "details": [{"field": "ogx", "message": "connection refused"}],
}
SEND_CHAT_MESSAGE_REQUEST_EXAMPLE: JsonValue = {
    "content": "Are fraud-flagged customers in region-07 also churning?"
}
