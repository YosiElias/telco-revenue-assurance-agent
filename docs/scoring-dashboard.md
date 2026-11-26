# Scoring dashboard contract

## API

Protected endpoints require authentication. Locally, use an OAuth2 bearer token in the `Authorization` header; unauthenticated requests receive HTTP 401.

- `POST /api/scoring/runs` starts an on-demand run and returns HTTP 202 with the observable `running` run.
- `GET /api/scoring/runs/latest` returns the latest run, including `running`, `completed`, or `failed` state.
- `GET /api/metrics` returns the latest completed run's aggregates and the latest run's status.
- `POST /api/chat/messages` sends an authenticated analyst question. Omit `session_id` to start a chat; send the returned `session_id` on later turns to preserve context. Session IDs are scoped to the authenticated analyst.
- `GET /healthz` is unauthenticated and reports API liveness.

Scoring reads every customer and transaction, invokes the churn, fraud, and QoE predictors, validates complete coverage, and commits all result rows and the completed run state in one database transaction. A failed run is marked failed and does not replace the last completed run's metrics.

The metrics response contains:

- `overall.churn_rate`: completed churn predictions labeled `Will Churn` divided by all completed churn predictions.
- `overall.fraud_count`: completed transaction predictions labeled `Fraud`.
- `overall.average_qoe`: average of all completed QoE predictions.
- `regions`: average QoE and customer count by customer region.
- `worst_region`: the region with the lowest average QoE; ties are resolved by region name in ascending order.

## Dashboard

The React dashboard uses TanStack Query for metrics. Starting a run invalidates the metrics query, and a running run polls for updates. The dashboard renders empty, loading, in-progress, failed, and completed states. When a later run fails, it displays the failure while retaining the last complete metrics.

The dashboard also renders an authenticated chat panel. It keeps one chat session while the analyst asks follow-up questions and can start a separate session without retaining the prior context.

## Agent tools

The FastAPI service constructs an OGX session with exactly four client-side Python SDK tools:

- `predict_churn(customer_ids)`
- `predict_fraud(customer_ids)`
- `predict_qoe(customer_ids)`
- `fetch_customer_data(customer_ids, fields=None)`

Inputs are validated before dispatch, prediction tools accept only customer IDs, and fetch accepts only documented customer and transaction fields. Unknown tools and raw feature payloads fail explicitly. Tool errors are sanitized so the model does not receive KServe protocol or database schema details. The model is instructed to ground its answer in structured tool results, compare churn, fraud, and QoE risk, rank by synthetic dollar weight where relevant, and recommend only a read-only review action.

## Deployment

The chart deploys the API and React image with separate Services and an edge-terminated OpenShift Route to the frontend. An OpenShift OAuth Proxy sidecar protects the Route and proxies to Nginx. Nginx forwards the proxy's identity headers with `/api/` requests to the API Service, and the API trusts those headers only when `TELCO_TRUST_OAUTH_PROXY=true`. A NetworkPolicy restricts API ingress to the frontend pod. The OAuth Proxy cookie secret is Secret-backed, its service account can perform TokenReview, and the API database URL is assembled from Secret keys. The browser receives no application bearer token.

The chart pins `ogx-ai` `0.8.7` and `llm-service` `0.5.13`. The default profile enables the Llama 3.1 8B Instruct vLLM model with the Llama JSON tool parser and points OGX at its cluster-local `/v1` endpoint. For a remote endpoint, set `agent.llm.onCluster=false`, set `ogx-ai.models.llama-3-1-8b-instruct.url` to the OpenAI-compatible `/v1` URL, and allow the remote CIDR in `agent.llm.remote.remoteCIDRs`; update the OGX and vLLM model IDs together when changing model identity. Put the remote API token in the `OGX_REMOTE_LLM_API_TOKEN` key of the `telco-ogx-llm-auth` Secret; by default the chart renders only an empty placeholder and never embeds the credential. Set `agent.llm.remote.createSecret=false` when that Secret already exists. For the default on-cluster model, pre-create the `huggingface-secret` required by the shared `llm-service` chart.
