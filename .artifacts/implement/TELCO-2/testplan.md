# Story Test Plan — TELCO-2

- **Source:** [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) `testing_strategy` and [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd)
- **Story:** [TELCO-2](01-context.md) — Predict churn from the latest billing cycle
- **Test cases:** 5

## TC-FR2-01: Churn uses the newest cycle and returns a label

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-2 (AC-1) | IC-3 | high | automated |

Test level — Integration (PostgreSQL + serving test endpoint).

### Preconditions

- Seed C1 with two cycles and configure distinguishable valid serving responses for the two feature sets.

### Steps

1. Call `predict_churn` with C1's ID and inspect the public label and the test endpoint's received features.

### Expected Results

- The request uses the latest cycle's features only. The returned label is associated with C1 and no older-cycle result is emitted.

## TC-FR2-02: Typed inference translation and service failures

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-2 (AC-2) | IC-3 | high | automated |

Test level — Contract integration.

### Preconditions

- Use the original experiment's known feature/output contract and a serving fixture that records inbound payloads.

### Steps

1. Exercise a valid prediction, then a failed serving response and a malformed output through the same tool.

### Expected Results

- The received feature order, shape, dtype, and model identity match the contract. Valid predictions map to labels and failures surface as domain errors.

## TC-FR2-03: Repeat cache and legitimate invalidation

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-2 (AC-3) | IC-3 | high | automated |

Test level — Integration (serving test endpoint).

### Preconditions

- Configure the measured endpoint with a valid result, model identity, and a known customer feature version.

### Steps

1. Call twice with the same effective input. Change the model or features, repeat, cause an error, then retry.

### Expected Results

- The unchanged call pair reaches the model once. Changed inputs reach the model again and return updated results. A failed call can be retried and does not overwrite a valid entry.

## TC-NFR1-02: Churn serving chart wiring

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-4) | IC-10 | high | automated |

Test level — Helm render.

### Preconditions

- Use the documented candidate runtime configuration and representative secret names.

### Steps

1. Render the chart for the selected deployment profile and inspect the churn endpoint and access resources.

### Expected Results

- There is a single clearly bound churn InferenceService with matching model identity, endpoint wiring and scoped references to credentials and network access.

## TC-NFR2-01: Churn runtime matches the original artifact

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-2 (AC-4) | IC-3 | high | automated |

Test level — Model compatibility check.

### Preconditions

- Obtain the original saved artifact and a known experiment input/output pair. Run in an environment with the candidate runtime or wrapper.

### Steps

1. Compare the candidate prediction and feature preprocessing with the original result. Record artifact/version evidence and the runtime selection.

### Expected Results

- The candidate accepts the verified feature contract and reproduces the known prediction within the experiment's applicable tolerance before it is selected.
