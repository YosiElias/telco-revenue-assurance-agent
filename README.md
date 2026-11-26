# Seed a synthetic telco revenue store

Build a deterministic, queryable synthetic telco data store for revenue assurance workflows.

## Overview

Revenue assurance analysts need consistent customer, billing, quality-of-experience, and transaction inputs before they can score risk or investigate anomalies. This quickstart seeds three pinned synthetic datasets into PostgreSQL, preserves their source values and labels, and exposes a safe customer-data fetch interface.

The data store links every RAFM transaction to one customer, retains every billing cycle, and derives customer-level dollar weights and latest-cycle views. Regional location, season, and weather generation is deterministic and supports tunable QoE–churn coupling without changing churn or fraud labels.

## Architecture

```mermaid
flowchart TB
  Churn[Churn billing cycles] --> Generator[Deterministic generator]
  QoE[Starlink QoE locations] --> Generator
  RAFM[RAFM transactions] --> Generator
  Generator --> Seeder[Schema-aware atomic seeder]
  Seeder --> PostgreSQL[(pgvector PostgreSQL)]
  Fetcher[Customer data fetcher] --> PostgreSQL
```

## Requirements

- Python 3.12 or later
- `uv` 0.9 or later
- Helm 3.12 or later for deployment rendering
- OpenShift 4.14 or later with OpenShift AI 2.22 or later
- Access to create a project and deploy Helm releases
- Network access to Hugging Face for the full dataset profile

## Local development

```bash
make setup
make lint
make test
make web-setup
make web-build
make web-test
```

Fixture integration uses the same `SeedRunner` and `CustomerDataFetcher` entry points as deployment. PostgreSQL integration requires a disposable database URL:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://user:password@localhost:5432/telco_test \
  make test-integration
```

Helm rendering does not require a cluster:

```bash
make helm-test
```

## Seed profiles

The deployment default is `--profile full`. It downloads all rows from these pinned sources:

| Dataset | Repository | Revision | File |
| --- | --- | --- | --- |
| Churn | `Omer1234567/telco-churn-synthetic` | `69a99a035871d404e76b3d3c241b149bf9f497a8` | `synthetic_customer_data_evenly_distributed.csv` |
| Starlink | `fenar/starlink` | `27941f466ccf12a15f91d22b5dd2247806b767d1` | `starlink_data.csv` |
| RAFM | `fenar/revenue_assurance` | `c80ac8cd7a60bbdead8f756bbb2481072cf1b345` | `telecom_revass_data.csv.xz` |

Fixture mode requires three explicit local paths and applies no hidden row limit:

```bash
uv run telco-seed --profile fixture \
  --churn-path packages/data-store/tests/fixtures/churn.csv \
  --qoe-path packages/data-store/tests/fixtures/qoe.csv \
  --rafm-path packages/data-store/tests/fixtures/rafm.csv
```

## Database interface

The schema retains source rows in `billing_cycles`, `qoe_locations`, and `transactions`; `customers` stores derived customer-level values. The `latest_customer_cycles` view selects each customer's newest billing row while all historical cycles remain queryable. A `seed_runs` row records the deterministic run key and expected counts.

The public Python interface is `CustomerDataFetcher.fetch_customer_data(customer_ids, fields)`. It accepts only documented customer and transaction fields, removes duplicate IDs, omits unknown IDs, and returns JSON-safe structured records.

## Churn prediction interface

The public prediction interface is `ChurnPredictor.predict_churn(customer_ids)`. It fetches each customer's latest billing cycle, converts the typed fields to the configured KServe V2 contract, maps numeric output to `Will Churn` or `Will Not Churn`, and caches only successful results. The cache key includes the customer, latest-cycle identity, feature values, model identity, and output mapping. See [docs/churn-model.md](docs/churn-model.md) for the full contract and deployment settings.

The public fraud interface is `FraudPredictor.predict_fraud(customer_ids)`. It fetches every transaction belonging to those customers, preserves each transaction/customer association, converts the RAFM fields to the configured KServe V2 contract, maps numeric output to `Fraud` or `Non-Fraud`, and caches only successful transaction-level results. See [docs/fraud-model.md](docs/fraud-model.md) for the full contract and deployment settings.

The public QoE interface is `QoePredictor.predict_qoe(customer_ids)`. It fetches each customer's assigned coordinates, season, and weather, preserves customer/location association across batches, converts the Starlink fields to the configured KServe V2 contract, and caches only successful scores. See [docs/qoe-model.md](docs/qoe-model.md) for the full contract and deployment settings.

## Scoring dashboard

The FastAPI service exposes authorized on-demand scoring and persisted PostgreSQL aggregates. The React dashboard loads those metrics with TanStack Query, refreshes them after a completed run, and preserves the last complete result when a later run fails. See [docs/scoring-dashboard.md](docs/scoring-dashboard.md) for the REST contract, aggregate definitions, and deployment boundary.

## Result investigation chat

The dashboard sends authenticated analyst questions to FastAPI and an OGX session. Follow-ups retain session context, and separate analyst sessions remain isolated. OGX can invoke exactly four direct Python SDK tools — `predict_churn`, `predict_fraud`, `predict_qoe`, and `fetch_customer_data` — with validated ID-based inputs. Responses are grounded in the structured customer and prediction results and recommend read-only review actions.

## Demo verification

Run the three architecture-defined analyst scenarios locally:

```bash
make demo-checks-fixture
```

After the Factory deploys the chart, use the same checks against the authenticated Route. See [docs/demo-checks.md](docs/demo-checks.md) for Route, authentication, LLM-profile, Helm, and fixture-derived expectation settings. Local and OpenShift results are reported independently.

## Deploy

Build the application images:

```bash
make build-all-images
```

For a self-contained model deployment, build the training image as part of
`make build-all-images`, then install with both
`aws-compatible-storage.enabled=true` and `modelTraining.enabled=true`. The Job
trains all three models from pinned Hugging Face datasets and publishes immutable
versioned artifacts to project-owned in-cluster S3. See
[docs/model-training.md](docs/model-training.md).

Update `chart/values.yaml` with your registry image and production database password, then install:

```bash
helm dependency build chart
helm install telco chart --namespace telco-agent --create-namespace
```

The chart pins `ai-architecture-charts/aws-compatible-storage` `0.2.0`, `pgvector` `0.5.9`, `ogx-ai` `0.8.7`, and `llm-service` `0.5.13`. It names the database Service and Secret `telco-pgvector` and creates a post-install/post-upgrade Job. The Job migrates the schema first, then invokes the same `telco-seed` entry point used locally and waits for schema readiness before writing.
The chart also deploys the FastAPI and React applications, their Services, and an edge-terminated OpenShift Route protected by an OpenShift OAuth Proxy sidecar. The proxy uses a Secret-backed cookie secret and a TokenReview-enabled service account; Nginx forwards the authenticated identity to FastAPI, and a NetworkPolicy restricts API ingress to that frontend. Database credentials come from Secrets, and the browser receives no application bearer token. The chart independently deploys the churn, RAFM, and QoE KServe InferenceServices. Each model has its own service account and network policy; all three share the `telco-model-storage` KServe storage Secret. Optional in-cluster S3 is fail-closed until either the three verified release artifacts and their SHA-256 checksums are supplied or the explicit training profile is enabled. See [docs/model-storage.md](docs/model-storage.md) and [docs/model-training.md](docs/model-training.md). The default OGX profile uses the on-cluster Llama 3.1 8B Instruct vLLM `/v1` endpoint; a remote OpenAI-compatible endpoint and model identity are configuration-driven, with the remote token supplied through a Secret.

## Repository structure

- `packages/data-store`: schema, source adapters, generator, seeder, fetcher, and tests
- `packages/api`: FastAPI scoring, metrics, authentication, and tests
- `packages/ui`: React dashboard, TanStack Query integration, and tests
- `packages/data-store/migrations`: Alembic schema migration
- `chart`: Helm chart with AWS-compatible storage, pgvector, OGX, and vLLM dependencies
- `docs`: model prediction contracts
- `containers/seed`: buildable seed image
- `containers/training`: buildable model-training image
- `.qs-factory`: approved architecture and pipeline specifications

## Technical details

- Full profile stores every source row and does not truncate source populations.
- Source row numbers and synthetic transaction IDs preserve provenance.
- Missing required values are repaired only from observed empirical values; labels are never repaired.
- Coordinates come from the original Starlink rows and are grouped by deterministic 10-degree regions.
- `Plan_Type` is the only RAFM field treated as constant per customer.
- Staged loads are atomically swapped into active tables, so a failed seed leaves the previous store intact.
