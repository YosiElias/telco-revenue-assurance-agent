# Story Test Plan — TELCO-6

- **Source:** [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) `testing_strategy` and [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd)
- **Story:** [TELCO-6](01-context.md) — Investigate the dashboard results with OGX chat
- **Test cases:** 5

## TC-FR6-01: Authenticated chat and isolated follow-ups

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-6 (AC-1) | IC-7 | high | automated |

Test level — API and UI integration (OGX test endpoint).

### Preconditions

- Use a test agent endpoint with a distinctive first-turn context and two separate authorized sessions.

### Steps

1. Send an analyst question and a follow-up through the dashboard integration. Begin a separate session with no first turn.

### Expected Results

- The first session's follow-up uses the original context, the separate session returns independent context, and responses are visible through the dashboard chat interface.

## TC-FR6-02: Exact four-tool Python SDK contract

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-6 (AC-2) | IC-9 | high | automated |

Test level — Contract integration.

### Preconditions

- Use a deterministic tool-request fixture and the existing test dataset and model endpoints.

### Steps

1. Exercise each named tool with approved arguments, repeat a successful prediction, and submit an unknown tool and a prediction with raw feature fields.

### Expected Results

- Exactly the four documented names expose ID-based prediction and optional fetch fields. The approved call returns domain data, the repeated call is cached, and invalid requests fail without reaching inference or exposing model transport details.

## TC-FR6-03: Cross-model analysis grounded in the synthetic store

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-6 (AC-3) | IC-8 | high | automated |

Test level — API integration (OGX and KServe test endpoints).

### Preconditions

- Seed a cohort with distinguishable churn, fraud, quality, and dollar-weight results. Configure a deterministic agent interaction exercising the corresponding tools.

### Steps

1. Ask why that cohort has concentrated risk and ask for the recommended review order.

### Expected Results

- The returned analysis ties its evidence, at-risk count, and dollar-weight rank to the fixture records. Fraud triage advice accounts for model overlap and affects no customer accounts.

## TC-NFR1-06: On-cluster and remote LLM profiles

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-4) | IC-8 | high | automated |

Test level — Helm render and HTTP contract.

### Preconditions

- Fetch the locked `ogx-ai` and `llm-service` dependencies. Configure one on-cluster profile and one authorized remote profile with test secret refs.

### Steps

1. Lint and render both profiles. Verify the resolved model ID, URL, and model-auth references, and send a test tool-calling exchange to the selected OpenAI-compatible endpoints.

### Expected Results

- The default resolves to the selected on-cluster Llama vLLM service. The remote profile uses the given `/v1` endpoint and credential reference without requiring a local GPU-backed LLM workload. Both support the expected model and tool exchange.

## TC-NFR1-07: Complete chart wiring and scoring regression

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-5) | IC-10 | high | automated |

Test level — Helm render and regression.

### Preconditions

- Use the unified chart with fixture Secret names and the validated scoring suite.

### Steps

1. Run dashboard and scoring regression tests. Inspect the rendered app, OGX, LLM, database and model relationships against the diagram and check the relevant access resources.

### Expected Results

- Scoring and metric tests continue passing. Each configured Service, port, model URL, account, policy and Secret reference matches the expected boundary and no credential value is embedded in the manifests.
