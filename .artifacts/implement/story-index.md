# Telco v1 implementation stories

## Start the handoff

From `.rhoai-qs/telco-revenue-assurance-agent`, invoke the Codex skill below. The vendored `/plan` reads the prepared context and test plan for the named local story.

```text
$implement-plan TELCO-1
```

For TELCO-1, use the existing `qs-factory/test-ai-workflows` branch with `qs-factory/architect-v1` as its local base. At handoff these branches and `origin/qs-factory/architect-v1` all point to architecture commit `313ee6e`. The existing tracked worktree change can stay in place for `/plan`. Stock `/code` checks for a clean worktree before syncing an existing feature branch.

Review the generated `02-plan.md` and run the code and validation phases for the same story ID. Before starting a dependent story, confirm its prerequisite commits on its chosen base, check that the local base and `origin/<base>` both resolve, and refresh its package citations and validation commands from that state.

## Story order

| Story | Outcome | Prerequisites | Deployment output or verification |
| --- | --- | --- | --- |
| [TELCO-1](TELCO-1/01-context.md) | [DEV] Seed and query the synthetic telco store | Architecture snapshot | `pgvector`, seeder image and Job |
| [TELCO-2](TELCO-2/01-context.md) | [DEV] Predict churn from the latest billing cycle | TELCO-1 | Churn KServe service and runtime configuration |
| [TELCO-3](TELCO-3/01-context.md) | [DEV] Predict fraud for each transaction | TELCO-1, TELCO-2 | RAFM KServe service and runtime configuration |
| [TELCO-4](TELCO-4/01-context.md) | [DEV] Score quality of experience for customer locations | TELCO-1, TELCO-2 | QoE KServe service and runtime configuration |
| [TELCO-5](TELCO-5/01-context.md) | [DEV] Run scoring and view revenue assurance metrics | TELCO-1, TELCO-2, TELCO-3, TELCO-4 | App images, Services, Route, OAuth2 and database wiring |
| [TELCO-6](TELCO-6/01-context.md) | [DEV] Investigate the dashboard results with OGX chat | TELCO-5 | `ogx-ai`, `llm-service`, on-cluster and remote LLM profiles |
| [TELCO-7](TELCO-7/01-context.md) | [DEV] Provision AWS-compatible model artifact storage | TELCO-2, TELCO-3, TELCO-4, TELCO-5 | Optional in-cluster S3, model bucket, artifact upload, and KServe wiring |
| [TELCO-8](TELCO-8/01-context.md) | [QE] Verify the three OpenShift demo flows | TELCO-5, TELCO-6, TELCO-7 | Runnable demo checks for the deployed chart |
| [TELCO-9](TELCO-9/01-context.md) | [DEV] Train and serve the three ML models | TELCO-1, TELCO-2, TELCO-3, TELCO-4, TELCO-7 | Optional self-contained training profile and trained-model serving |

TELCO-3 and TELCO-4 independently reuse the common prediction code from TELCO-2. TELCO-5 waits for all three model stories. TELCO-7 provisions opt-in model artifact storage before TELCO-8 runs the real demo scenarios after the Factory installs the chart. Each deployment change has a Helm render check.

## Architecture sources

The design files govern stack, protocols, chart selections, and delivery boundaries. The PRD supplies synthetic data requirements and analyst behavior where compatible with the architecture.

| Input | SHA-256 |
| --- | --- |
| [.qs-factory/designs/architecture-spec.yaml](../../.qs-factory/designs/architecture-spec.yaml) | `fa2c877b1d103092dab4fec8a98a4d35a2e9a6da7660ff3ee875dac48c3537c8` |
| [.qs-factory/designs/architecture-diagram.mmd](../../.qs-factory/designs/architecture-diagram.mmd) | `e26bd2147e1b7fed196979906c647aa82359ede096b456eb1f2f0dbcc88eaf1e` |
| [.qs-factory/prds/prd.md](../../.qs-factory/prds/prd.md) | `99e986286746a147da622f7b1d17b213e80e355e05a8f570d0c8dc62a2228751` |
| [.qs-factory/pipeline/prd-features.yaml](../../.qs-factory/pipeline/prd-features.yaml) | `48628815f4624f04a8c97216c8a78481a57f6a8f6e09efd3d4389d6913f2f687` |
| [.qs-factory/pipeline/kb-scores.yaml](../../.qs-factory/pipeline/kb-scores.yaml) | `b5596372c2fe8a1ca7130d8e42b235abcea0975e588ddca4b808d052b1829f49` |

The original design's diagram pointer omits `.qs-factory/`. Story citations use the actual diagram path above.

The shared chart names are fixed by the architecture. TELCO-1 and TELCO-6 verify compatible released versions and lock them during implementation. TELCO-2 through TELCO-4 verify the original model artifacts and serving options independently. TELCO-7 adds the storage prerequisite that the original delivery boundary intentionally deferred.

## Coverage matrix

The local FR/NFR and IC identifiers connect the PRD, architecture interfaces, stories, and their tests. Each story context maps every acceptance criterion to test cases.

| Requirement | Behavior | Stories |
| --- | --- | --- |
| FR-1 | Seed and query the synthetic telco data using the three experiment datasets and the specified join and generation rules. | [TELCO-1](TELCO-1/01-context.md) |
| FR-2 | Return per-customer churn predictions from the latest billing cycle using the existing churn model. | [TELCO-2](TELCO-2/01-context.md), [TELCO-5](TELCO-5/01-context.md) |
| FR-3 | Return per-transaction fraud classifications using the existing RAFM model. | [TELCO-3](TELCO-3/01-context.md), [TELCO-5](TELCO-5/01-context.md) |
| FR-4 | Return location-level QoE scores using the existing Starlink model. | [TELCO-4](TELCO-4/01-context.md), [TELCO-5](TELCO-5/01-context.md) |
| FR-5 | Let analysts trigger scoring on demand and view persisted churn, fraud, and regional QoE summaries. | [TELCO-5](TELCO-5/01-context.md), [TELCO-6](TELCO-6/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| FR-6 | Let analysts investigate the three models together in chat and receive evidence, revenue-at-risk ranking, and advice. | [TELCO-6](TELCO-6/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| FR-7 | Verify the three canned analyst questions against synthetic data and all three prediction tools. | [TELCO-8](TELCO-8/01-context.md) |
| NFR-1 | Ship a unified OpenShift AI Helm deployment with configurable model endpoints, on-cluster LLM and remote fallback. | [TELCO-1](TELCO-1/01-context.md), [TELCO-2](TELCO-2/01-context.md), [TELCO-3](TELCO-3/01-context.md), [TELCO-4](TELCO-4/01-context.md), [TELCO-5](TELCO-5/01-context.md), [TELCO-6](TELCO-6/01-context.md), [TELCO-7](TELCO-7/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| NFR-2 | Use the existing trained artifacts and keep serving protocol and preprocessing behind the prediction tools. | [TELCO-2](TELCO-2/01-context.md), [TELCO-3](TELCO-3/01-context.md), [TELCO-4](TELCO-4/01-context.md), [TELCO-6](TELCO-6/01-context.md), [TELCO-7](TELCO-7/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| NFR-3 | Keep demo scale and v1 boundaries, including the full datasets, on-demand runs, and no numeric chat latency target. | [TELCO-1](TELCO-1/01-context.md), [TELCO-5](TELCO-5/01-context.md), [TELCO-6](TELCO-6/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| GAP-9 | Add a post-v1 self-contained profile that trains the three pinned models and serves them through the existing prediction contracts. | [TELCO-9](TELCO-9/01-context.md) |

| Interface | Contract | Stories |
| --- | --- | --- |
| IC-1 | Data generation and seed Job to PostgreSQL. | [TELCO-1](TELCO-1/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| IC-2 | Structured `fetch_customer_data` and database queries using customer IDs and optional fields. | [TELCO-1](TELCO-1/01-context.md), [TELCO-2](TELCO-2/01-context.md), [TELCO-3](TELCO-3/01-context.md), [TELCO-4](TELCO-4/01-context.md), [TELCO-5](TELCO-5/01-context.md) |
| IC-3 | `predict_churn` to the churn inference service. | [TELCO-2](TELCO-2/01-context.md), [TELCO-5](TELCO-5/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| IC-4 | `predict_fraud` to the RAFM inference service. | [TELCO-3](TELCO-3/01-context.md), [TELCO-5](TELCO-5/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| IC-5 | `predict_qoe` to the Starlink inference service. | [TELCO-4](TELCO-4/01-context.md), [TELCO-5](TELCO-5/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| IC-6 | React and FastAPI scoring and metrics REST contracts with PostgreSQL aggregation. | [TELCO-5](TELCO-5/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| IC-7 | React and FastAPI analyst-chat REST contract. | [TELCO-6](TELCO-6/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| IC-8 | FastAPI and OGX session integration, with OpenAI-compatible LLM inference. | [TELCO-6](TELCO-6/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| IC-9 | OGX Python SDK registry and dispatch for the four domain tools. | [TELCO-6](TELCO-6/01-context.md), [TELCO-8](TELCO-8/01-context.md) |
| IC-10 | Rendered Helm deployment and its OpenShift Route, Service, secret, and workload connections. | [TELCO-1](TELCO-1/01-context.md), [TELCO-2](TELCO-2/01-context.md), [TELCO-3](TELCO-3/01-context.md), [TELCO-4](TELCO-4/01-context.md), [TELCO-5](TELCO-5/01-context.md), [TELCO-6](TELCO-6/01-context.md), [TELCO-7](TELCO-7/01-context.md), [TELCO-8](TELCO-8/01-context.md) |

| Component in the architecture spec | Story references |
| --- | --- |
| `frontend` | [TELCO-5](TELCO-5/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| `backend` | [TELCO-5](TELCO-5/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| `agent-orchestration` | [TELCO-6](TELCO-6/01-context.md) |
| `llm-serving` | [TELCO-6](TELCO-6/01-context.md) |
| `database` | [TELCO-1](TELCO-1/01-context.md) |
| `churn-model-serving` | [TELCO-2](TELCO-2/01-context.md) |
| `fraud-model-serving` | [TELCO-3](TELCO-3/01-context.md) |
| `qoe-model-serving` | [TELCO-4](TELCO-4/01-context.md) |
| `prediction-tools` | [TELCO-2](TELCO-2/01-context.md), [TELCO-3](TELCO-3/01-context.md), [TELCO-4](TELCO-4/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| `data-fetch-tool` | [TELCO-1](TELCO-1/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| `data-generator` | [TELCO-1](TELCO-1/01-context.md) |

| Diagram line | Connection | Stories |
| --- | --- | --- |
| L3 | User → OpenShift Route | [TELCO-5](TELCO-5/01-context.md) |
| L4 | OpenShift Route → React dashboard | [TELCO-5](TELCO-5/01-context.md) |
| L5 | React dashboard → FastAPI over authenticated REST | [TELCO-5](TELCO-5/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| L6 | FastAPI → PostgreSQL for metrics | [TELCO-5](TELCO-5/01-context.md) |
| L7 | FastAPI → OGX | [TELCO-6](TELCO-6/01-context.md) |
| L8 | OGX → vLLM over an OpenAI-compatible API | [TELCO-6](TELCO-6/01-context.md) |
| L9 | OGX → cached prediction tools through the Python SDK | [TELCO-6](TELCO-6/01-context.md) |
| L10 | OGX → data-fetch tool through the Python SDK | [TELCO-6](TELCO-6/01-context.md) |
| L11 | Prediction tools → data fetch by customer IDs | [TELCO-2](TELCO-2/01-context.md), [TELCO-3](TELCO-3/01-context.md), [TELCO-4](TELCO-4/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| L12 | Data fetch → PostgreSQL over SQL | [TELCO-1](TELCO-1/01-context.md), [TELCO-2](TELCO-2/01-context.md), [TELCO-3](TELCO-3/01-context.md), [TELCO-4](TELCO-4/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| L13 | Prediction tools → churn KServe v2 | [TELCO-2](TELCO-2/01-context.md) |
| L14 | Prediction tools → RAFM KServe v2 | [TELCO-3](TELCO-3/01-context.md) |
| L15 | Prediction tools → QoE KServe v2 | [TELCO-4](TELCO-4/01-context.md) |
| L16 | Data generator → PostgreSQL | [TELCO-1](TELCO-1/01-context.md) |

## Knowledge-base traceability

The source excerpts are from the Factory checkout at `0e3ea02c46c34178d95dacd540212b0383fda46c`. Each story records the original component match reason, the applicable technique, the peer example, and a test. Peer files are cited as recorded in the local KB.

| Architecture KB entry | Stories carrying the reference |
| --- | --- |
| [architectures/agent-orchestration.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/agent-orchestration.md) | [TELCO-6](TELCO-6/01-context.md) |
| [architectures/mcp-tool-integration.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/mcp-tool-integration.md) | [TELCO-2](TELCO-2/01-context.md), [TELCO-3](TELCO-3/01-context.md), [TELCO-4](TELCO-4/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| [architectures/model-serving-gateway.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/model-serving-gateway.md) | [TELCO-2](TELCO-2/01-context.md), [TELCO-3](TELCO-3/01-context.md), [TELCO-4](TELCO-4/01-context.md) |
| [components/fastapi-backend.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/components/fastapi-backend.md) | [TELCO-1](TELCO-1/01-context.md), [TELCO-5](TELCO-5/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| [components/llamastack.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/components/llamastack.md) | [TELCO-6](TELCO-6/01-context.md) |
| [components/model-serving.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/components/model-serving.md) | [TELCO-6](TELCO-6/01-context.md) |
| [components/pgvector.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/components/pgvector.md) | [TELCO-1](TELCO-1/01-context.md) |
| [components/react-frontend.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/components/react-frontend.md) | [TELCO-5](TELCO-5/01-context.md), [TELCO-6](TELCO-6/01-context.md) |
| [components/vllm.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/components/vllm.md) | [TELCO-6](TELCO-6/01-context.md) |
| [deployment/container-build-mlserver-model-unwrap-multistage.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/container-build-mlserver-model-unwrap-multistage.md) | [TELCO-2](TELCO-2/01-context.md) |
| [deployment/helm-kserve-mlserver-sklearn-minio-rawdeployment.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/helm-kserve-mlserver-sklearn-minio-rawdeployment.md) | [TELCO-3](TELCO-3/01-context.md) |
| [deployment/helm-kserve-runtime-deployer-job-inline-rbac.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/helm-kserve-runtime-deployer-job-inline-rbac.md) | [TELCO-2](TELCO-2/01-context.md) |
| [deployment/helm-seed-job-dual-curl-python-rag-ingestion.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/helm-seed-job-dual-curl-python-rag-ingestion.md) | [TELCO-1](TELCO-1/01-context.md) |
| [deployment/makefile-multi-image-runtime-type-deploy-switch.md](../../../../core/skills/qs-extract-knowledge/knowledge-base/deployment/makefile-multi-image-runtime-type-deploy-switch.md) | [TELCO-4](TELCO-4/01-context.md) |

## Delivery boundaries

- OpenShift AI is the deployment target. Use disposable PostgreSQL data and test service endpoints for local validation.
- The dashboard and agent share cached ID-based prediction tools. Preserve the domain contract across the chosen per-model runtimes, the direct Python SDK path, and the OGX → vLLM OpenAI-compatible connection.
- Use the specified synthetic data and existing trained artifacts. Keep scoring on demand. The demo scenarios cover high churn, fraud overlap, and priority region without a numeric chat latency target.
- Use the relational architecture and the existing KServe-compatible artifact locations. The design excludes RAG, vector search, a separate storage service, and automated customer actions.
