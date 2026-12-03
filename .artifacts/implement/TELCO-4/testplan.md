# Story Test Plan — TELCO-4

- **Source:** [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) `testing_strategy` and [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd)
- **Story:** [TELCO-4](01-context.md) — Score quality of experience for customer locations
- **Test cases:** 4

## TC-FR4-01: Assigned location-to-score association

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-4 (AC-1) | IC-5 | high | automated |

Test level — Integration (PostgreSQL + serving test endpoint).

### Preconditions

- Seed two IDs with different locations, empirical weather and season. Give them different known test scores.

### Steps

1. Call `predict_qoe` in both input orders and compare each request's features and result.

### Expected Results

- The service receives the seeded location and context for each ID. Scores map back to the correct locations independently of input order.

## TC-FR4-02: QoE contract, cached repeat, and invalid responses

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-4 (AC-2) | IC-5 | high | automated |

Test level — Contract integration.

### Preconditions

- Use a serving test endpoint with the verified QoE feature/score contract and a failing case.

### Steps

1. Call twice for unchanged data, change relevant seeded features, then exercise a malformed response and retry.

### Expected Results

- The valid repeat reuses the correct score. A changed location/context is rescored. Invalid responses surface a domain error and remain retryable.

## TC-NFR1-04: QoE serving chart wiring

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-3) | IC-10 | high | automated |

Test level — Helm render.

### Preconditions

- Configure the selected QoE runtime and test artifact and credential references.

### Steps

1. Lint and render the chart and inspect the endpoint wired to the QoE tool.

### Expected Results

- The QoE endpoint, runtime, and credential configuration match one another and the other model service identities remain distinct.

## TC-NFR2-03: QoE runtime matches the original artifact

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-2 (AC-3) | IC-5 | high | automated |

Test level — Model compatibility check.

### Preconditions

- Use the original Starlink artifact, preprocessing, and one or more known test vectors.

### Steps

1. Send the known vectors through the candidate runtime and compare the resulting scores.

### Expected Results

- The candidate matches the original input contract and expected scores within the documented applicable tolerance before selection.
