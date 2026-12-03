# Story Test Plan — TELCO-1

- **Source:** [.qs-factory/designs/architecture-spec.yaml](../../../.qs-factory/designs/architecture-spec.yaml) `testing_strategy` and [.qs-factory/designs/architecture-diagram.mmd](../../../.qs-factory/designs/architecture-diagram.mmd)
- **Story:** [TELCO-1](01-context.md) — Seed and query the synthetic telco store
- **Test cases:** 7

## TC-FR1-01: Repeatable seed and original record retention

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-1 (AC-1) | IC-1 | high | automated |

Test level — Integration (PostgreSQL).

### Preconditions

- Use an empty disposable PostgreSQL database and small fixtures from the three data shapes with a fixed generator seed.

### Steps

1. Apply schema and run seed once. Save source keys, trained-field values, labels, and the logical result counts.
2. Retry the same seed and fetch the same customers and transactions.

### Expected Results

- The seed creates the expected fixture records once, and retries keep the same logical keys and counts. Source fields and labels match the fixtures.

## TC-FR1-02: Mean dollar weight and latest billing cycle

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-1 (AC-2) | IC-2 | high | automated |

Test level — Integration (PostgreSQL).

### Preconditions

- Customer C1 has older and newer cycles with bills 20 and 80. Its two RAFM transactions belong to the same customer.

### Steps

1. Seed and fetch C1's transaction records, billing history, and latest-cycle view.

### Expected Results

- Both transactions resolve to C1. C1's dollar weight is 50, the newer cycle supplies the latest score inputs, and original bills remain 20 and 80.

## TC-FR1-03: Geography, weather, and configurable regional coupling

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-1 (AC-3) | IC-1 | high | automated |

Test level — Unit and integration.

### Preconditions

- Use multiple fixture regions, source coordinates, source weather and season classes, and a fixed random seed.

### Steps

1. Run the generator with coupling disabled and enabled. Query the resulting regional assignments and weather/season distributions.

### Expected Results

- Coordinates come from the fixture distribution. Nearby locations group together and weather and season use empirical classes with regional consistency. Coupling affects assignment while original labels stay unchanged.

## TC-FR1-04: Required fields and per-customer RAFM values

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-1 (AC-3) | IC-1 | high | automated |

Test level — Unit and integration.

### Preconditions

- Include missing required inputs and multiple RAFM transactions assigned to one customer. Pin the fixture's per-customer fields in the plan.

### Steps

1. Generate records and fetch all expected transactions and required fields for the customer.

### Expected Results

- Required fields are populated with supported values. Designated constant fields match across the customer's transactions.

## TC-FR1-05: Fetch by IDs and optional fields

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| FR-1 (AC-4) | IC-2 | high | automated |

Test level — Integration (PostgreSQL).

### Preconditions

- Seed two customers and more than one transaction for the requested customer.

### Steps

1. Fetch one existing and one unknown ID with a selected customer and transaction field set. Repeat with an invalid field.

### Expected Results

- The projection includes the requested customer's matching records and fields only. The invalid request returns a validation failure and exposes no other rows.

## TC-NFR1-01: Seed Job and database deployment contract

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-1 (AC-5) | IC-10 | high | automated |

Test level — Helm render and integration.

### Preconditions

- Fetch the locked chart dependency and configure disposable database Secret refs with test names.

### Steps

1. Lint and render the chart. Exercise seed start with a delayed schema and then with migrations complete.

### Expected Results

- The render includes a persistent pgvector-backed PostgreSQL service, Secret-backed credentials and a seed Job wired to that service. The seeder reports its terminal outcome and only writes after schema readiness.

## TC-NFR3-01: Deployment seed mode keeps the full input populations

| Requirement | Interface Change | Priority | Automation |
| --- | --- | --- | --- |
| NFR-3 (AC-1) | IC-1 | high | automated |

Test level — seed configuration and full-input integration.

### Preconditions

- Use pinned snapshots of the three approved datasets. Read their input counts before invoking the default full seed configuration.

### Steps

1. Verify on test inputs that the deployment configuration selects the full population mode. Run the same seed entry point with the actual snapshots when they are available.

### Expected Results

- The full profile processes every record in the approved snapshots, including all billing cycles and RAFM transactions and the full Starlink sampling population. Fixture limits apply only in a fixture configuration.
