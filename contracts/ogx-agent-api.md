# OGX Agent API — `contracts/ogx-agent-api.md`

**Owner:** agent-orchestration (ogx-ai chart, stock)
**Consumers:** backend (`packages/api`)
**Change policy:** owner-only; a consumer needing a change returns to the main
agent.

The backend drives a **client-side tool-calling loop** against OGX's
OpenAI-compatible endpoint. OGX holds no session or agent state for this
design — the backend owns sessions, history, and tool execution; all state
travels in the message list. The ogx-ai chart stays stock (no MCP servers, no
toolgroups, no custom run config, no custom image): OGX 1.x removed the
agents/safety APIs, and the four tools execute in the backend process.

## Guarantees (ogx-agent-api contract)

- **Side effects:** Inference only. OGX holds no session or agent state — the
  backend owns sessions, history, and tool execution; all state travels in the
  message list.
- **Errors:** Model-not-found (404) triggers the pinned model-ID candidate
  fallback, then the working id is cached in-process; connection failures
  surface as the api-http 503 UPSTREAM_UNAVAILABLE envelope, never
  200-with-traceback.
- **Timeouts / retries:** `LLM_TIMEOUT_SECONDS` (default 180s) per
  chat.completions call; no in-loop retries — a failed call fails the turn
  loudly.
- **Ordering:** Message-list order is preserved; each assistant `tool_calls`
  message must precede its tool-result messages, and history windowing may
  only drop them as an atomic group.
- **Versioning:** The OpenAI-compatible surface is the contract; the
  registered model id is the versioning unit (a model swap changes id + vLLM
  tool-call parser + chat template together, with no agent-code change).

## 1. Endpoint and client

- Service: `ogx-ai:8321` (cluster-local; no Route exposes OGX). Client base
  URL: `http://ogx-ai:8321/v1` — the OpenAI SDK appends `/chat/completions`
  itself, so the base URL must end at `/v1`.
- Auth: Bearer `OGX_API_KEY` (placeholder value `fake` in-cluster — OGX's
  run-config uses an api_token fake).
- Base-URL normalization (the backend's client must accept all of these and
  always resolve to a URL ending at `/v1` with no `/chat/completions`
  suffix): `...:8321`, `...:8321/v1`, `...:8321/v1/chat/completions`.
  Never parse the Kubernetes-injected `OGX_PORT`/`OGX_SERVICE_PORT` env
  (tcp://host:port form) for the client URL.
- The backend's OpenAI client points at OGX, **never directly at vLLM**.
- Health: `GET /v1/health` (200 when serving); model list: `GET /v1/models`.

## 2. Model-ID candidate resolution

OGX lists models provider-prefixed, so the registered id may 404 while a
prefixed form works (or the reverse after OGX 1.x changes). The backend tries
in order, retrying **only on 404 / model-not-found**:

1. `llama-3-1-8b-instruct/meta-llama/Llama-3.1-8B-Instruct` — this first
   candidate is `AGENT_MODEL_ID` (its default value): the env var **prefixes**
   the frozen candidate order (the configured id is tried first, then the
   remaining pinned candidates), it does not override the list
2. `llama-3-1-8b-instruct`
3. `meta-llama/Llama-3.1-8B-Instruct`

The first working id is cached in-process for the loop and the session;
subsequent calls use it without retries. Candidate exhaustion is a
configuration error (mapped to 500, not 503 — see `contracts/errors.md` §4).

## 3. Wire contract — `POST /v1/chat/completions`

Request (the backend sends `tools` on every turn; `tool_choice` defaults to
`"auto"`, with a one-shot `"required"` nudge when the model answers without
calling tools):

```json
{
  "model": "meta-llama/Llama-3.1-8B-Instruct",
  "messages": [
    { "role": "system", "content": "You are a telco revenue assurance analyst assistant..." },
    { "role": "user", "content": "Why is the churn rate high in region-07?" },
    {
      "role": "assistant",
      "content": null,
      "tool_calls": [
        {
          "id": "call_abc123",
          "type": "function",
          "function": {
            "name": "fetch_customer_data",
            "arguments": "{\"region\": \"region-07\", \"table\": \"customers\"}"
          }
        }
      ]
    },
    {
      "role": "tool",
      "tool_call_id": "call_abc123",
      "name": "fetch_customer_data",
      "content": "{\"result_id\": \"...\", \"row_count\": 4231, \"truncated\": true}"
    }
  ],
  "tools": [
    {
      "type": "function",
      "function": {
        "name": "predict_churn",
        "description": "Predict churn risk for the given customers on their latest billing cycle.",
        "parameters": { "type": "object", "properties": { "customer_ids": { "type": "array", "items": { "type": "string" } } }, "required": ["customer_ids"] }
      }
    }
  ],
  "tool_choice": "auto"
}
```

Response with tool calls (round trip continues — the backend executes each
call in-process, appends the `role: tool` results, and re-invokes):

```json
{
  "choices": [
    {
      "message": {
        "role": "assistant",
        "content": null,
        "tool_calls": [
          {
            "id": "call_def456",
            "type": "function",
            "function": {
              "name": "predict_churn",
              "arguments": "{\"customer_ids\": [\"CUST-100234\"]}"
            }
          }
        ]
      },
      "finish_reason": "stop"
    }
  ],
  "usage": { "prompt_tokens": 3120, "completion_tokens": 96, "total_tokens": 3216 }
}
```

Final response (no `tool_calls` — the loop exits and this content is the
turn's answer):

```json
{
  "choices": [
    {
      "message": { "role": "assistant", "content": "In region-07, churn concentrates where QoE is worst..." },
      "finish_reason": "stop"
    }
  ],
  "usage": { "prompt_tokens": 4180, "completion_tokens": 349, "total_tokens": 4529 }
}
```

### Quirks the consumer must tolerate (all verified against OGX 1.x)

- **finish_reason lies:** OGX may return `finish_reason: "stop"` even when
  `tool_calls` are present (forced `tool_choice` confuses the field). Always
  check `message.tool_calls` regardless of `finish_reason`.
- **Malformed JSON arguments:** `function.arguments` is a JSON *string* that
  may be malformed. `json.loads` sits inside the validation try-block; a
  `JSONDecodeError` becomes a `role: tool` error result
  (`{"error": "..."}` content) so the model can recover — never a crashed
  turn.
- **Unknown tool names:** answered with an error dict as the tool-result
  content (`{"error": "Unknown tool: <name>"}`), never an exception.
- **Multi-chunk arguments:** if a stream is ever consumed, tool-call
  arguments arrive incrementally and must be accumulated by delta index; v1's
  buffered turns still handle multi-chunk arguments in recorded fixtures.
- **String "null", bare-string and stringified-JSON arrays:** quantized
  models may emit the literal string `"null"` for every optional parameter
  they want to leave unset, a bare string where a list is expected, and a
  JSON array serialized as a string (vLLM documents the last as a known
  Llama parser issue — "generating an array serialized as string instead of
  an array"; all verified against OGX 1.x serving
  `llama-3-3-70b-instruct-w8a8`). The backend's tool dispatcher normalizes
  all three shapes at its single execution point before validation — string
  "null" becomes JSON null; a string for a list-typed parameter is decoded
  as JSON first, so a stringified array becomes the array itself and a
  double-encoded bare string unwraps to the decoded one-element list, with
  the bare-string one-element-list fallback kept for anything that is not
  valid JSON — while malformed outer JSON and genuinely invalid values
  still fail as error results. The wire format is unchanged; this is
  consumer-internal tolerance, and the system prompt additionally tells the
  model to omit unused parameters rather than sending "null".

## 4. Message-list rules (ordering guarantee)

- Message-list order is preserved end to end; the loop appends only
  (assistant messages, then one `role: tool` result per tool call, in call
  order).
- Each assistant `tool_calls` message must precede its tool-result messages;
  history windowing (context management) may only drop an assistant
  `tool_calls` message **together with all of its tool results** as one
  atomic group — dropping a tool result alone orphans the pair and makes
  Llama hallucinate.
- The `content` of a `role: tool` message is a JSON string (compact domain
  result or error object — see `contracts/errors.md` §5), with `tool_call_id`
  and `name` set.

## 5. Timeouts, retries, failure mapping

- `LLM_TIMEOUT_SECONDS` (default 180s) per chat.completions call — multi-tool
  turns against an 8B model on shared GPUs are slow. No in-loop retries: a
  failed call fails the turn loudly.
- Connection failures / timeouts / 5xx from OGX surface at the API edge as
  the 503 `UPSTREAM_UNAVAILABLE` envelope (`details[0].field = "ogx"`), never
  200-with-error-body or a traceback.
- The turn as a whole runs under `AGENT_TURN_DEADLINE_SECONDS` (280s); on
  expiry the loop stops and returns a graceful partial response marked
  truncated (api-http guarantee — not an OGX concern).

## 6. Loop bounds (the backend's obligations on this surface)

The backend's loop over this endpoint is bounded: `AGENT_MAX_ITERATIONS`
(default 20) LLM round trips per turn, a same-tool loop detector breaking
after 5 consecutive iterations calling one tool, and a one-shot
`tool_choice: "required"` nudge (plus plain-text tool-call detection) when
the model answers without calling tools. Exactly 4 tools are registered:
`predict_churn`, `predict_fraud`, `predict_qoe`, `fetch_customer_data` (see
`contracts/prediction-tools-api.md` and `contracts/data-api.md` §5). Token
accounting accumulates `usage` across the loop.

## 7. Verification

- **Provider:** `make helm-template` — ogx-ai model registration (provider
  `llama-3-1-8b-instruct`, model_id `meta-llama/Llama-3.1-8B-Instruct`,
  derived base_url) and Service `ogx-ai:8321`.
- **Consumer:** `uv run pytest packages/api/tests/test_agent_loop.py` against
  a fake OGX speaking this contract (tool-call round trip, candidate
  fallback, finish_reason quirk).
