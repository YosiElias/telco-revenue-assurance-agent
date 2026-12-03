# Story Context — TELCO-6

## Story Summary

- **Title:** Investigate the dashboard results with OGX chat
- **Type:** [DEV]
- **Jira:** N/A. `TELCO-6` is the local story identifier.
- **Epic:** Telco revenue assurance
- **Feature:** Telco Revenue Assurance Agent v1

### User Story

As a revenue assurance analyst, I want to ask why churn, fraud, or quality is concentrated in a customer segment so that I can prioritize an evidence-based review.

### Acceptance Criteria

1. **AC-1** The dashboard chat sends authenticated analyst questions to FastAPI and an OGX session. A follow-up in that session retains its context and a separate session remains isolated.
2. **AC-2** OGX invokes exactly `predict_churn`, `predict_fraud`, `predict_qoe`, and `fetch_customer_data` through the direct Python SDK tool boundary. Three prediction inputs use customer IDs. The fetch input adds optional fields. Invalid or unknown calls fail explicitly and the agent never receives serving protocol or raw database schema details.
3. **AC-3** A representative chat response uses structured data and the relevant model predictions to report the affected customers, compare risk across dimensions, rank customers by synthetic dollar weight where relevant, and suggest a follow-up action. Fraud overlap advice accounts for churn risk and dollar weight.
4. **AC-4** The shared chart pins compatible `ogx-ai` and `llm-service` releases, links OGX to the OpenAI-compatible vLLM `/v1` endpoint for Llama 3.1 8B Instruct by default, and supports a configured remote endpoint when the cluster lacks GPU capacity. Changing the endpoint or model identity requires configuration only.
5. **AC-5** The chat implementation preserves the already tested dashboard scoring behavior and keeps OAuth2, service authentication, network policies, and Secret references wired across the full deployment.

### Implementation Guidance

- Treat the YAML and diagram as the authority for the chosen tools, protocols, and chart roles. Check how the chosen OGX release supports the direct SDK integration and record evidence before locking the wiring.
- Use existing tools to obtain evidence on customer slices. Keep response text grounded in structured results and follow the PRD for ranking and fraud triage. Advice is read-only with no operator actions.
- Confirm current chart version, option names, Service ports, tool-calling parser compatibility, and secret references using the actual `ogx-ai` and `llm-service` packages and [shared chart repository](https://github.com/rh-ai-quickstart/ai-architecture-charts). Verify both LLM deployment modes.

### Testing Approach

Use the [story test plan](testplan.md) to map all 5 cases to implementation tasks. Exercise public behavior and relevant service boundaries with fixtures before full deployment.

| Acceptance criterion | Test cases |
| --- | --- |
| AC-1 | `TC-FR6-01` |
| AC-2 | `TC-FR6-02` |
| AC-3 | `TC-FR6-03` |
| AC-4 | `TC-NFR1-06` |
| AC-5 | `TC-NFR1-07` |

### Dependencies

| Story | Status | Merged | Risk |
| --- | --- | --- | --- |
| [TELCO-5](../TELCO-5/01-context.md) | Pending at architecture snapshot | No | Run scoring and view revenue assurance metrics. Verify this dependency on the chosen base before planning. |

## Design Context

### Relevant Design Sections

- **components.agent-orchestration** Use OGX Technology Preview with the four named ID-based Python tools and OGX-managed reasoning and session state. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L67–99.
- **components.llm-serving** Use `llm-service` for Llama 3.1 8B Instruct on vLLM with a GPU configuration sized for L4/A10 class hardware and a remote fallback. Keep model selection configuration-driven. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L101–126.
- **integration_patterns + testing_strategy** Preserve the FastAPI → OGX → OpenAI `/v1` path and direct Python SDK tool dispatch from the diagram. Use the authenticated model and database boundaries and no numeric chat latency SLA. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L298–354.
- **components.backend + components.frontend** Use the existing FastAPI and React/TanStack workspace and preserve the independent dashboard aggregation path. [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) L23–65.
- **Topology** [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd) L5, L7, L8, L9, L10, L11, L12.

```mermaid
flowchart TB
  Frontend -->|REST 🔒| Backend[FastAPI API]
  Backend --> OGX{{ogx-ai}}
  OGX -->|OpenAI API| LLM{{llm-service / vLLM}}
  OGX -->|Python SDK| PredTools[Prediction Tools + Cache]
  OGX -->|Python SDK| DataFetch[Data Fetch Tool]
  PredTools -->|Customer IDs| DataFetch
  DataFetch -->|SQL 🔒| DB
```

Open the design spans and the relevant diagram span. Read the cited PRD and KB excerpts as needed to lock interfaces. Start with `components/fastapi-backend.md`, `components/react-frontend.md`, `architectures/agent-orchestration.md` for implementation patterns. Keep the stock `/plan` citation-read budget.

#### Knowledge-base references

The excerpts below record the design's selected patterns and how Telco will exercise them. The peer paths come from the referenced local KB snapshots. Resolve the source revision when going beyond an excerpt.

- **backend** Design match — FastAPI backend patterns for agent orchestration, tool execution, and database access. Reuse FastAPI dependency and service structure to isolate the chat provider from the REST handler and scope the database session. KB example — ai-virtual-agent `backend/app/database.py` and `backend/app/services/runners/base.py`. Verify with `TC-FR6-01`. [components/fastapi-backend.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/components/fastapi-backend.md) L56–112, L153–190. [ai-virtual-agent](https://github.com/rh-ai-quickstart/ai-virtual-agent)
- **frontend** Design match — React UI component patterns with TanStack Router/Query for dashboard and chat. Reuse typed REST service/hook layering for chat/session state and exercise visible follow-up or error behavior. KB example — multi-agent-loan-origination frontend `services/applications.ts` and `hooks/use-applications.ts` (paths as scoped in KB). Verify with `TC-FR6-01`. [components/react-frontend.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/components/react-frontend.md) L224–255, L351–372. [multi-agent-loan-origination](https://github.com/rh-ai-quickstart/multi-agent-loan-origination)
- **backend** Design match — Agent orchestration patterns for tool-calling workflows. Reuse the normalized provider boundary and validate structured tool arguments before touching data or models. KB example — ai-virtual-agent `backend/app/services/runners/base.py` and data-governance-co-pilot `packages/copilot/src/copilot/providers/tool_validation.py`. Verify with `TC-FR6-02`. [architectures/agent-orchestration.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/agent-orchestration.md) L63–108, L537–578. [ai-virtual-agent](https://github.com/rh-ai-quickstart/ai-virtual-agent) · [data-governance-co-pilot](https://github.com/rh-ai-quickstart/data-governance-co-pilot)
- **agent-orchestration** Design match — Agent orchestration patterns for tool-calling workflows. Reuse explicit registration and argument validation to bind the fixed four-tool surface to the selected OGX Python SDK path. KB example — data-governance-co-pilot `packages/copilot/src/copilot/providers/llama_stack.py` L106–143 and `packages/copilot/src/copilot/providers/tool_validation.py`. Verify with `TC-FR6-02`. [architectures/agent-orchestration.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/agent-orchestration.md) L537–578. [data-governance-co-pilot](https://github.com/rh-ai-quickstart/data-governance-co-pilot)
- **agent-orchestration** Design match — LlamaStack/OGX orchestration patterns for agents and tool calling. Use the configurable vLLM endpoint, provider/session boundary and OpenAI-facing API pattern. Match the exact OGX API and chart documented for that release. KB example — data-governance-co-pilot `packages/copilot/src/copilot/providers/llama_stack.py` and multi-agent-loan-origination `config/llamastack/run.yaml`. Verify with `TC-FR6-01`, `TC-NFR1-06`. [components/llamastack.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/components/llamastack.md) L343–386, L1615–1644. [data-governance-co-pilot](https://github.com/rh-ai-quickstart/data-governance-co-pilot) · [multi-agent-loan-origination](https://github.com/rh-ai-quickstart/multi-agent-loan-origination)
- **agent-orchestration** Design match — Tool integration patterns for caching implementation. Reuse cached domain responses for repeated agent tool calls. The design fixes direct SDK invocation, so caching stays inside the shared prediction path. KB example — ansible-log-analysis `src/alm/tools/loki_tools.py` L127–137. Verify with `TC-FR6-02`. [architectures/mcp-tool-integration.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/architectures/mcp-tool-integration.md) L327–373. [ansible-log-analysis](https://github.com/rh-ai-quickstart/ansible-log-analysis)
- **llm-serving** Design match — vLLM serving patterns for Llama models on KServe. Reuse umbrella-chart endpoint switching, configuration of the served model ID, and readiness probes. Keep one configurable provider boundary for both LLM modes. KB example — peoplemesh `peoplemesh-umbrella/Chart.yaml`, `peoplemesh-umbrella/values.yaml`, and `charts/vllm/templates/token-secret.yaml`. Verify with `TC-NFR1-06`. [components/vllm.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/components/vllm.md) L134–159, L206–219. [peoplemesh](https://github.com/rh-ai-quickstart/peoplemesh)
- **llm-serving** Design match — Model serving deployment patterns for vLLM and KServe integration. Reuse the single-model serving and tool-parser compatibility checks. Confirm the correct Llama variant, tool settings, service URL and authenticated readiness for this dependency. KB example — data-governance-co-pilot `helm/qwen3-model/values.yaml` and `helm/qwen3-model/templates/inferenceservice.yaml` (different model, deployment pattern only). Verify with `TC-FR6-02`, `TC-NFR1-06`. [components/model-serving.md](../../../../../core/skills/qs-extract-knowledge/knowledge-base/components/model-serving.md) L257–314, L374–398. [data-governance-co-pilot](https://github.com/rh-ai-quickstart/data-governance-co-pilot)

### PRD Requirements Covered

- **FR-5** Let analysts trigger scoring on demand and view persisted churn, fraud, and regional QoE summaries. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L21–31.
- **FR-6** Let analysts investigate the three models together in chat and receive evidence, revenue-at-risk ranking, and advice. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L21–36.
- **NFR-1** Ship a unified OpenShift AI Helm deployment with configurable model endpoints, on-cluster LLM and remote fallback. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–97.
- **NFR-2** Use the existing trained artifacts and keep serving protocol and preprocessing behind the prediction tools. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L71–88.
- **NFR-3** Keep demo scale and v1 boundaries, including the full datasets, on-demand runs, and no numeric chat latency target. [.qs-factory/prds/prd.md](../../../.qs-factory/prds/prd.md) L90–117.

### Story Test Plan

[testplan.md](testplan.md) defines 5 test cases. IDs `TC-FR6-01`, `TC-FR6-02`, `TC-FR6-03`, `TC-NFR1-06`, `TC-NFR1-07`.

## Codebase Context

### Affected Components

#### Telco quickstart scaffold

- **Location:** `chart/`, with [Chart.yaml](../../../chart/Chart.yaml), [values.yaml](../../../chart/values.yaml), and the existing model access test template.
- **Current patterns:** The architecture snapshot has a template chart and no app packages, CI configuration, or project test harness.
- **What changes:** Extend the existing FastAPI and React packages with chat/session components. Add OGX provider configuration and dependencies to the existing umbrella chart.
- **Existing tests:** Chart lint and render were run against the scaffold. Update the cited package paths, signatures, and checks from the approved prerequisite commits before planning.

### Cited, not opened

| Path | Why |
| --- | --- |
| [Story index](../story-index.md) | Dependency order, source fingerprints, and coverage matrix. |

### Relevant Types and Interfaces

- **IC-7** React and FastAPI analyst-chat REST contract.
- **IC-8** FastAPI and OGX session integration, with OpenAI-compatible LLM inference.
- **IC-9** OGX Python SDK registry and dispatch for the four domain tools.
- **IC-10** Rendered Helm deployment and its OpenShift Route, Service, secret, and workload connections.

### Relevant APIs

Use the React-to-FastAPI REST chat session boundary, the OGX session/tool API verified for the chart release, and an OpenAI-compatible `/v1` model endpoint. Reuse the previously delivered ID-based Python tools.

## Repository Topology

- **Origin:** `rh-ai-quickstart/telco-revenue-assurance-agent`
- **Type:** Direct based on the configured Git origin. The GitHub `isFork` field was unavailable during handoff.
- **Default PR target:** `main`, confirmed from `origin/HEAD`.
- **Local base:** A branch containing the validated prerequisite commits with a resolvable `origin/<base>` ref for the stock Git checks. Confirm the actual base when invoking this story.

## Validation Profile

### Commit Format

- **Pattern:** `feat: <description>` for new behavior, `test: <description>` for the QE tests.
- **Discovered from:** Conventional commit messages on the Telco branch. The test-only story uses the corresponding conventional type.

### Pre-PR Checks (ordered)

These are the intended workspace commands supplied by the preceding stories. Verify actual commands and required inputs on the selected base.

1. `make setup` — install the workspace dependencies from the lockfiles after the bootstrap task. Use the affected package install when working on a later story.
2. `make lint` — run existing lint and formatting checks for the applicable workspaces.
3. `make test` — run workspace unit and contract suites. Use the affected pytest or frontend test file for task feedback.
4. `make test-integration` — exercise the relevant boundaries with a disposable database and test service endpoints. Document required inputs in the repo.
5. `make helm-depend` — build from the locked chart dependencies.
6. `make helm-lint` — lint the chart.
7. `make helm-template` — render the chart and run the story's manifest assertions.
8. `make build-all-images` — build the applicable Containerfiles using the configured image builder.

### PR Conventions

- **Title format:** Describe the scoped change in the repository's conventional style.
- **PR template:** Default. The architecture snapshot has no custom template.
- **Description guidance:** Record verified acceptance criteria, local checks, and any live checks still pending.

### Coverage Tooling

- **Command:** Establish Python coverage with pytest-cov in TELCO-1. Use the workspace's frontend coverage command once TELCO-5 introduces React tests.
- **Report location:** Use the chosen runner's generated coverage report for each changed package.
- **View command:** Review the runner summary and line or branch details for new public behavior.
- **Minimum new-code coverage:** 90% default from `implement` unless the project defines its own threshold.

### Discovered from

- The existing Telco Git history, scaffold chart, architecture testing strategy, and the Factory workspace bootstrapping and deployment conventions.

## Open Questions

- **Inbound contract:** Lock session and chat REST payloads and verify SDK registration and dispatch against the selected OGX release.
- **Story boundary:** Chat, four-tool registry and LLM deployment modes. End-to-end run across the real cluster is TELCO-8.
- **Spec vs AC:** The architecture defines the three prediction inputs as IDs and requires the Python SDK. Confirm current OGX capabilities without changing the selected boundary.
- **Missing knob:** Verify model alias, actual parser/tool options, fallback configuration, and reasonable client timeouts from the deployed chart contract.
- **Placement:** Extend the existing API/UI, tool workspace and umbrella chart.
- **Runtime dependency:** Verify the selected published OGX and llm-service versions, model access and L4/A10 profile. Use test endpoints for local checks and credential references for live profiles.
- **Shared-state predicate:** Tie session identity to authenticated requests and cover isolation between analyst sessions.
