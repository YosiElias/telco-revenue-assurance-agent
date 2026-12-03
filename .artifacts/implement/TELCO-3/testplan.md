# Story Test Plan — TELCO-3

- **Source:** [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) `testing_strategy` and [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd)
- **Story:** [TELCO-3](01-context.md) — Predict fraud for each transaction
- **Test cases:** 4

## TC-FR3-01: Multiple transactions for one customer

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-3 (AC-1) | IC-4 | high | automated |

Test level — Integration (PostgreSQL + serving test endpoint).

### Preconditions

- Seed two transactions under C1 and another under C2. Choose fixtures with differing fraud labels.

### Steps

1. Call `predict_fraud` for C1. Compare returned transaction IDs and labels to the fixtures.

### Expected Results

- Both C1 transactions appear with their respective labels. The C2 transaction is absent and labels remain associated with the original transaction IDs.

## TC-FR3-02: Typed batch and cached repeat with failure handling

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-3 (AC-2) | IC-4 | high | automated |

Test level — Contract integration.

### Preconditions

- Configure a measured serving test endpoint against the verified RAFM payload contract.

### Steps

1. Exercise a batched request, repeat it, and then use a changed batch whose response is malformed.

### Expected Results

- The endpoint receives the compatible typed features. Equivalent valid inputs reuse their result. A malformed response produces a domain error without a mismatched fraud label.

## TC-NFR1-03: RAFM serving chart wiring

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-3) | IC-10 | high | automated |

Test level — Helm render.

### Preconditions

- Set test model location and credential references for the selected runtime.

### Steps

1. Lint and render the chart. Resolve the RAFM service, runtime, and artifact references in the output.

### Expected Results

- The RAFM InferenceService uses the selected runtime and its configured artifact and authentication. Churn remains independently addressable.

## TC-NFR2-02: RAFM matches the original artifact

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-2 (AC-3) | IC-4 | high | automated |

Test level — Model compatibility check.

### Preconditions

- Obtain the original artifact, its preprocessing, and a reference transaction with known output.

### Steps

1. Score that input with the candidate runtime or wrapper and compare the label to the original experiment.

### Expected Results

- Input encoding and fraud classification match the verified original before selecting the runtime.
