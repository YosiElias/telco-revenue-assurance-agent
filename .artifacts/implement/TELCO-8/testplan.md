# Story Test Plan — TELCO-8

- **Source:** [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) `testing_strategy` and [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd)
- **Story:** [TELCO-8](01-context.md) — Verify the three OpenShift demo flows
- **Test cases:** 4

## TC-FR7-01: High churn explanation after scoring

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-7 (AC-1) | IC-6 | high | automated |

Test level — End-to-end (OpenShift after deploy).

### Preconditions

- Deploy through the Factory with a known synthetic fixture, original model services, valid analyst authentication, and the model artifact access satisfied by TELCO-7.

### Steps

1. Trigger on-demand scoring, confirm fresh metrics, and ask why churn is high through the chat UI or public API.
2. Ask which at-risk customers to review first.

### Expected Results

- The dashboard shows fixture-derived counts and regional QoE. The analysis cites the affected cohort, compares model evidence and orders at-risk customers by dollar weight where requested.

## TC-FR7-02: Fraud overlap accounts for retention risk

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-7 (AC-2) | IC-9 | high | automated |

Test level — End-to-end (OpenShift after deploy).

### Preconditions

- Choose a fixture with both overlapping and non-overlapping flags and distinct dollar weights.

### Steps

1. Ask whether fraud-flagged customers are also churning through the deployed chat surface.

### Expected Results

- The reported overlap agrees with observed scores and uses dollar weight and churn risk in the recommended review. The interaction performs no account change.

## TC-FR7-03: Priority region follows the fixture

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-7 (AC-2) | IC-7 | high | automated |

Test level — End-to-end (OpenShift after deploy).

### Preconditions

- Use a fixture in which the high-risk region can be changed with generator inputs.

### Steps

1. Ask which region to prioritize. Repeat the scenario for a different known outlier.

### Expected Results

- The answer identifies the fixture-derived priority region and explains it with the available QoE, churn and fraud evidence in both runs.

## TC-NFR1-08: Fixture runner and live OpenShift boundaries

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-3) | IC-10 | high | automated |

Test level — Local harness contract and OpenShift smoke.

### Preconditions

- Use a fixture API locally. For live execution, use a Factory-deployed chart and an authorized analyst account with the configured runtime and model artifact access.

### Steps

1. Run the scenario harness with fixture responses and exercise its failure reporting. Once deployed, check Helm/application health and run the scenarios through the Route with valid and missing authorization.

### Expected Results

- The harness reports specific acceptance failures even with fixture endpoints. OpenShift verification reports whether the authenticated Route, real model/tool paths and LLM profile actually work, and unauthorized access is rejected.
