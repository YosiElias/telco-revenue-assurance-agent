# Scoring dashboard contract

## API

Protected endpoints require authentication. Locally, use an OAuth2 bearer token in the `Authorization` header; unauthenticated requests receive HTTP 401.

- `POST /api/scoring/runs` starts an on-demand run and returns HTTP 202 with the observable `running` run.
- `GET /api/scoring/runs/latest` returns the latest run, including `running`, `completed`, or `failed` state.
- `GET /api/metrics` returns the latest completed run's aggregates and the latest run's status.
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

## Deployment

The chart deploys the API and React image with separate Services and an edge-terminated OpenShift Route to the frontend. An OpenShift OAuth Proxy sidecar protects the Route and proxies to Nginx. Nginx forwards the proxy's identity headers with `/api/` requests to the API Service, and the API trusts those headers only when `TELCO_TRUST_OAUTH_PROXY=true`. A NetworkPolicy restricts API ingress to the frontend pod. The OAuth Proxy cookie secret is Secret-backed, its service account can perform TokenReview, and the API database URL is assembled from Secret keys. The browser receives no application bearer token. The chart does not include LLM resources; those are introduced by the chat story.
