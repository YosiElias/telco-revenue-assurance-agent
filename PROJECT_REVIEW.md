# Telco Revenue Assurance Agent — Full Project Review

## Scope and Method

This review covers the complete `telco-revenue-assurance-agent` quickstart demo for Red Hat OpenShift AI. The goal was to assess whether a new user can deploy and run the demo reliably on the first try, and to review security, OpenShift AI integration, data/model correctness, observability, testing, and documentation accuracy.

The repository was scouted and split into 15 components. Each component was reviewed by a dedicated subagent focused on the aspects below, and every selected finding was re-verified against the source code (including reproducing the Helm rendering failures with `helm template`) before being included here.

### Review Aspects

- **Security** — authentication, authorization, secrets, TLS, network exposure, supply-chain integrity
- **First-run reliability** — deterministic deployment, dependency availability, fail-fast behavior, idempotency
- **Deployment UX** — prerequisites, defaults, route discovery, documentation accuracy
- **OpenShift AI integration** — KServe, DSPA, KFP, OGX, model serving, storage
- **Data/model correctness** — SQL safety, schema accuracy, train/test leakage, output contracts
- **Observability** — liveness/readiness semantics, job status accuracy, metrics
- **Testing and contracts** — unit, integration, E2E, and contract drift

## Findings by Component

Each component lists at most the two highest-priority, verified findings.

### 1. Deployment Orchestration & First-Run UX

1. **Critical — The backend requests an OGX model ID that OGX never registers.** The root `Makefile` constructs `OGX_MODEL_ID` as a prefixed value (`<model-key>/<model-name>`), but the OGX chart registers the default model under its plain Hugging Face ID (`meta-llama/Llama-3.1-8B-Instruct`). A default deployment therefore configures the backend with an unregistered model ID, and chat requests fail on first use. References: `Makefile:53`, `deploy/helm/ogx-ai/values.yaml:147`.

2. **Critical — Built images and deployed image tags diverge.** The root `Makefile` builds and pushes all images with `VERSION` (for example `0.1.0`), but `deploy/Makefile` computes `IMAGE_TAG` from a `VERSION` variable it never defines, producing a `-dev` tag that was never pushed. Components deployed through `deploy/Makefile` reference that nonexistent tag and end up in `ImagePullBackOff`. References: `Makefile:101`, `deploy/Makefile:45`, `deploy/Makefile:283`.

### 2. Build & Supply Chain

1. **Critical — The storage chart dependency lock is unusable on any other machine.** `Chart.lock` points the `aws-compatible-storage` dependency at a developer-local path (`file:///Users/ecisse/...`) that does not exist in the repository and disagrees with the HTTPS repository declared in `Chart.yaml`. Anyone running `helm dependency build` from a fresh clone will fail. References: `deploy/helm/aws-compatible-storage/Chart.yaml:8`, `deploy/helm/aws-compatible-storage/Chart.lock:3`.

2. **High — Every container image is built from mutable `latest` base tags.** All eight Dockerfiles (backend, data-generator, pipeline-base, frontend, scoring, data-fetch, predictor, and the frontend runtime stage) use `:latest` base images, so the same commit can produce different images over time and a future base-image change can break the demo. References: `backend/Dockerfile:3`, `tools/data-fetch/Dockerfile:1`, `tools/predictor/Dockerfile:1`.

### 3. Agent Runtime

1. **High — The frozen tool contract has drifted from the agent implementation.** `docs/contracts/tools.json` declares a frozen four-tool interface (`query_db`, `predict_churn`, `predict_fraud`, `predict_qoe`), but `agent/config.py` defines nine tools including `cross_metric_count`, `count_customers`, `list_customers`, `fetch_customer_data`, and `fetch_transaction_data`. Consumers relying on the documented contract will not match runtime behavior. References: `docs/contracts/tools.json:4`, `agent/config.py:139`.

2. **High — Tool parameter types are corrupted when converted for OpenAI function calling.** The runner maps every non-list parameter type to JSON Schema type `"string"`, even though the agent defines `bool` and `int` parameters. The model therefore receives incorrect parameter schemas and may pass strings where booleans or integers are required. References: `agent/runner.py:53`, `agent/config.py:173`, `agent/config.py:193`.

### 4. Backend API

1. **Critical — The backend Helm chart does not render with default values.** Running `helm template` on `deploy/helm/backend` fails with a YAML parse error: the `backend.secretKey` helper emits `DATABASE_URL` on an unindented new line, producing an invalid `key:` field in the Deployment. A default `helm install` of the backend cannot succeed. References: `deploy/helm/backend/templates/deployment.yaml:36`, `deploy/helm/backend/templates/_helpers.tpl:33`.

2. **High — The API is exposed with wildcard CORS and no authentication.** The FastAPI app allows origins `["*"]` with all methods and headers, and the `/api/chat` routes have no authentication or authorization checks, so any origin can invoke chat sessions and delete existing ones. References: `backend/main.py:52`, `backend/routes/chat.py:15`.

### 5. Data-Access Service

1. **Critical — The data-fetch chart fails to install without undocumented database credentials.** With default values, `helm template` fails inside the chart-managed Secret because `database.username` and `database.password` are empty. The deployment guide’s quick-deploy sequence does not provide these values, so a first-time install of `data-fetch` fails. References: `deploy/helm/tools/data-fetch/templates/secret.yaml:16`, `deploy/DEPLOY_README.md:33`.

2. **Medium — Transaction queries are unbounded when no per-customer limit is set.** When `limit_per_customer` is `None`, the query returns every transaction for the requested customer IDs with no row cap, which can exhaust memory on large batches. References: `tools/data-fetch/queries.py:54`.

### 6. Predictor Service

1. **Critical — The churn model’s KServe output contract does not match the predictor validator.** The churn training pipeline exports its KServe output as `predict` with datatype `INT64`, but the predictor validates the same output as `FP64`. Churn inference responses will fail validation at runtime, breaking churn predictions even when the model itself is healthy. References: `demo/pipelines/03-telco-churn-kfp-pipeline.py:243`, `tools/predictor/predictors.py:468`.

2. **Medium — Preprocessing artifacts are pickle-loaded from S3 without integrity verification.** The predictor downloads `.joblib` artifacts (a pickle-based format) from S3 and loads them directly with `joblib.load`. Anyone who can write to the model bucket can execute arbitrary code in the predictor pod; artifacts should be checksum-verified or signed. References: `tools/predictor/features.py:126`.

### 7. Batch Scoring

1. **Critical — Prediction failures are swallowed and the scoring Job still succeeds.** Churn, fraud, and QoE batch loops catch every exception, log a warning, and continue; the Job then exits successfully even if all predictions fail. Downstream users see a green, completed Job with missing or empty scores. References: `scoring/score.py:68`, `scoring/score.py:81`, `scoring/score.py:94`.

2. **Medium — The scoring Job uses a fixed name and cannot be safely rerun.** The Kubernetes Job is named `scoring` with no generate name or cleanup step, so applying the manifest a second time conflicts with the existing Job and blocks reruns. References: `deploy/build/scoring/job.yaml:4`.

### 8. Synthetic Data Generation

1. **Critical — The documented quick deploy omits required database configuration.** The deployment guide’s quick-deploy sequence installs the data-generator chart without providing `DATABASE_URL` or database credential values, while the generated Job requires a `DATABASE_URL` secret. Following the README as written leaves the first-run data-generation step unable to run. References: `deploy/DEPLOY_README.md:41`, `deploy/helm/data-generator/templates/job.yaml:52`.

2. **Medium — External Hugging Face datasets are not pinned to revisions.** The generator references three dataset IDs without commit hashes or versions, so dataset changes upstream can silently alter the generated data and break reproducibility of the demo. References: `data-generator/generate.py:51`.

### 9. ML Training Pipelines

1. **High — TLS verification is disabled in all three pipeline clients.** The KFP clients for the fraud, churn, and QoE pipelines all pass `verify_ssl=False`, which disables certificate validation against the pipeline endpoint and exposes runs to man-in-the-middle attacks. References: `demo/pipelines/01-telco-revass-randomforest-pipeline.py:392`, `demo/pipelines/03-telco-churn-kfp-pipeline.py:325`, `demo/pipelines/starlink_qoe_pipeline.py:598`.

2. **Medium — The QoE pipeline fits encoders and scaler on the full dataset before splitting.** `LabelEncoder` and `StandardScaler` are fit on the entire dataframe, and only afterwards is the data split into train and test sets. Information from the test set leaks into preprocessing, producing over-optimistic QoE evaluation results. References: `demo/pipelines/starlink_qoe_pipeline.py:61`, `demo/pipelines/starlink_qoe_pipeline.py:81`.

### 10. KServe Model Serving

1. **Critical — The fraud InferenceService points at the wrong storage path.** The fraud serving manifest uses storage path `models/fraud`, while the training pipeline uploads the model to `models/fraud/1/model.onnx` and the sibling churn and QoE services both use `models/<name>/1`. The fraud model will fail to load from storage at runtime. References: `deploy/serving/rafm-inferenceservice.yaml:40`, `demo/pipelines/01-telco-revass-randomforest-pipeline.py:327`.

2. **Medium — Liveness probes use the model-ready endpoint.** Both the churn and fraud ServingRouters configure their liveness probe against `/v2/models/{name}/ready`, conflating process liveness with model readiness. A model that loads slowly or fails to load triggers pod restart loops instead of a clear readiness failure. References: `deploy/serving/churn-servingruntime.yaml:39`, `deploy/serving/rafm-servingruntime.yaml:39`.

### 11. OGX / LLM Integration

1. **High — The OGX integration test chart dependencies point to nonexistent paths.** The test chart references `file://../../llm-service/helm`, `file://../helm`, and `file://../../pgvector/helm`, but the actual charts live directly under `deploy/helm/llm-service`, `deploy/helm/ogx-ai`, and `deploy/helm/pgvector` without a nested `helm/` directory. The integration test chart cannot resolve its dependencies. References: `deploy/helm/ogx-ai/tests/Chart.yaml:13`.

2. **High — Custom local model IDs are not propagated to the LLM service.** The `deploy-llm-service` target enables a model by key but never sets that model’s `id`, and the InferenceService template renders `--model {{ $model.id }}`. Selecting a custom `LLM_MODEL_NAME` that is not one of the chart’s preset models produces an empty `--model` argument and a broken deployment. References: `deploy/Makefile:253`, `deploy/helm/llm-service/templates/inference-service.yaml:115`.

### 12. Infrastructure & Data Stores

1. **Critical — S3-compatible storage ships known credentials with routes enabled.** The storage chart defaults to `s4admin`/`s4secret`, an `admin`/`changeme` console account, and enabled Routes for the S3 API. Anyone who can reach the cluster route can authenticate with publicly documented credentials and access demo data and models. References: `deploy/helm/aws-compatible-storage/values.yaml:9`, `deploy/helm/aws-compatible-storage/values.yaml:15`.

2. **High — DSPA ignores the external S3 host override.** `deploy-pipelines` hardcodes `S3_HOST_FQDN` to the in-cluster service DNS name regardless of the user-provided `S3_HOST`, and the DSPA manifest consumes only `${S3_HOST_FQDN}`. Deployments that genuinely need an external S3 endpoint silently keep using the internal address. References: `deploy/Makefile:271`, `deploy/values/dspa/dspa.yaml:27`.

### 13. Frontend

1. **Critical — The default frontend chart renders an invalid NGINX configuration.** The chart defaults `backendUrl` to an empty string, and the NGINX template substitutes it directly into `proxy_pass ${BACKEND_URL};`, producing `proxy_pass ;`. A default `helm install` of the frontend creates a pod whose NGINX config fails to load. References: `deploy/helm/frontend/values.yaml:67`, `frontend/nginx/default.conf.template:2`.

2. **Medium — Local development has no `/api` proxy.** `vite.config.ts` configures the dev server host but no proxy for `/api`, so `npm run dev` and Vite preview cannot reach the backend and the dashboard shows fetch errors unless the backend is separately exposed and CORS is used. References: `frontend/vite.config.ts:14`.

### 14. Observability

1. **Medium — Readiness probes do not check dependencies.** The backend, data-fetch, and predictor `/health` endpoints return a static `{"status": "ok"}` and are used for both liveness and readiness. Pods report Ready even when the database or model endpoints are unavailable, so traffic routes to pods that cannot serve requests. References: `backend/routes/health.py:6`, `tools/data-fetch/main.py:50`, `tools/predictor/main.py:86`, `deploy/helm/tools/predictor/templates/deployment.yaml:101`.

2. **High — Scoring failures are invisible in job status.** Because the scoring Job swallows prediction exceptions and exits successfully, OpenShift and any monitoring based on Job status show a green, completed run even when every prediction failed. References: `scoring/score.py:68`.

### 15. Tests, Contracts & Documentation

1. **High — Frontend E2E tests validate the removed offline demo.** The Playwright test expects a frontend-only dashboard with hardcoded values such as `$2.4M` and an “AI backend is not connected yet” message, but the dashboard now fetches live data from `/api/metrics/dashboard`. The E2E suite tests behavior that no longer exists and cannot catch real regressions. References: `frontend/tests/e2e/demo.spec.ts:3`.

2. **Medium — Backend metrics tests mock fewer queries than the route executes.** The test’s mock session returns three sequential query results, but the dashboard route executes four queries (customers, transactions, regions, QoE). The metrics tests fail or mask the real query behavior depending on mock ordering. References: `backend/tests/test_metrics.py:35`, `backend/routes/metrics.py:83`.

## Summary

The most urgent first-run blockers are the Helm rendering failures in the backend and data-fetch charts, the divergent image tags, the OGX model ID mismatch, the fraud model storage path, and the frontend’s empty `BACKEND_URL` default. The most urgent security issues are the known S3 credentials with exposed routes, disabled TLS verification in the pipeline clients, and unauthenticated API access with wildcard CORS. Fixing the deployment-orchestration and chart-default issues first will give new users the highest chance of a successful first-run demo.
