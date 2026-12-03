# Story Test Plan — TELCO-5

- **Source:** [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) `testing_strategy` and [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd)
- **Story:** [TELCO-5](01-context.md) — Run scoring and view revenue assurance metrics
- **Test cases:** 4

## TC-FR5-01: On-demand scoring persists observable results

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-5 (AC-1) | IC-6 | high | automated |

Test level — Integration (API + PostgreSQL + serving test endpoints).

### Preconditions

- Seed customer and transaction fixtures and configure measured endpoints for all three known model results.

### Steps

1. Trigger scoring through the authorized API. Wait for the public outcome and read the result summary through a new request.

### Expected Results

- All three tools process the relevant fixtures, the run completes, and requests made through a new API session see the persisted metrics.

## TC-FR5-02: Dashboard aggregate and computed worst region

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-5 (AC-2) | IC-6 | high | automated |

Test level — API and UI contract.

### Preconditions

- Seed persisted predictions with known counts and QoE. Use an outlier region with a name chosen by the fixture.

### Steps

1. Load the dashboard and compare its metrics to the expected aggregate values. Complete a second run with changed results.

### Expected Results

- The dashboard displays the expected overall churn rate, fraud count, regional QoE and computed worst region. Displayed metrics refresh after the second completion.

## TC-FR5-03: Scoring states and failed-run result publication

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-5 (AC-3) | IC-6 | high | automated |

Test level — API and UI integration.

### Preconditions

- Start with an empty fixture. Then create a successful result and configure a later scoring failure.

### Steps

1. Load the empty view, trigger scoring, and exercise the failed run after a successful one.

### Expected Results

- The analyst sees empty, in-progress and failure states where appropriate. The failed attempt leaves the last complete metrics available.

## TC-NFR1-05: App build and authorized request wiring

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-4) | IC-10 | high | automated |

Test level — Build and Helm render.

### Preconditions

- Build the app images with test tags and set representative OAuth and database Secret references.

### Steps

1. Render the chart, resolve the Route/Service/deployment connections, and exercise FastAPI's authorized and rejected request paths in a local contract test.

### Expected Results

- Route, Service, and container ports match and the frontend reaches the expected authenticated backend boundary. Credentials resolve through configured Secret refs and unauthenticated requests do not return protected metrics.
