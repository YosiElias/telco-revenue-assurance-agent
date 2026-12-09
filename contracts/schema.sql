-- ============================================================================
-- contracts/schema.sql — store-schema contract
-- Owner:     data-fetch-tool (packages/data)
-- Consumers: database (pgvector subchart + migration/seed Jobs), data-generator
-- Change policy: owner-only. A consumer needing a change returns to the main
-- agent; a schema change is a contract amendment plus a new Alembic revision.
-- ============================================================================
--
-- The whole application schema for the analytical store (customers,
-- transactions) and the application tables (chat, scoring, seed marker).
-- This file is what the migration head is tested against: the ORM models in
-- packages/data/src/data/models.py, this file, and the Alembic head
-- (packages/data/alembic/versions/, currently 002) must agree with zero
-- drift (uv run pytest packages/data/tests/test_schema_parity.py).
--
-- Guarantees (store-schema contract):
--   Side effects — DDL only. Applied by the migration Job (a post-install /
--   post-upgrade Helm hook running packages/data/src/data/migrate.py inside
--   the api image), never at request time. The seed Job is the only bulk
--   writer; the backend writes only chat/scoring rows through data-api.
--   Errors — n/a (DDL). The migration Job exits non-zero on an unreachable
--   database or a failed migration and retries via backoffLimit.
--   Timeouts / retries — the migration Job waits for database readiness
--   (bounded poll) before `alembic upgrade head`; backoffLimit 3,
--   restartPolicy OnFailure.
--   Ordering — Alembic revision chain with zero-padded ids; the head must
--   match this file. Consumers gate on EXPECTED_MIGRATION_VERSION before
--   first use.
--   Versioning — a new revision extends the chain; an applied revision is
--   never rewritten.
--
-- Revision: 002 (the shipped head; EXPECTED_MIGRATION_VERSION default "002").
--   001 — initial schema.
--   002 — customers gains the churn model's ten remaining trained-on features
--         (CallMinutes ... EscalationFlag, DOUBLE PRECISION, features.json
--         order); the three renamed RAFM columns revert to their
--         source-experiment names (MobileWallet_Use, Personal_Pin_Used,
--         Cellular_Location_Distance).
--
-- Notes:
--   * The `alembic_version` table is created and managed by Alembic itself
--     and is intentionally NOT part of this file.
--   * The pgvector chart's init Job runs CREATE EXTENSION vector on the
--     application database unconditionally; v1 uses no vector features, so
--     this file contains no extension SQL.
--   * Column-naming rule: dataset-derived columns keep their source-experiment
--     names verbatim (quoted, mixed case: "CustomerID", "Plan_Type", ...),
--     because the Telco-AIX preprocessing reindexes request rows against the
--     training artifacts' feature names and any rename would insert a
--     translation layer into the prediction path. Quickstart-added columns
--     (customer_id, latitude, region, ...) are snake_case. The data generator
--     maps HuggingFace dataset columns onto these names.
--   * The customers table is BILLING-CYCLE grain, not customer grain: the
--     source churn dataset is ~113k billing-cycle rows with several cycles
--     per CustomerID, and the PRD requires all cycle rows to stay in the
--     store. Per-customer attributes assigned by the generator (latitude,
--     longitude, region, season, weather, plan_type, dollar_weight) are
--     constant per CustomerID; the generator and its tests enforce that
--     constancy.
--   * transactions.customer_id is a SOFT reference to customers."CustomerID":
--     a hard FOREIGN KEY is impossible because customers."CustomerID" is not
--     unique (cycle grain). The generator guarantees every transaction's
--     customer_id exists in customers.
--   * customers.plan_type is the denormalized per-customer constant and must
--     equal that customer's transactions."Plan_Type" (the generator enforces
--     the equality; divergence would mis-slice fraud analyses).
--   * ML-consumed numeric columns are DOUBLE PRECISION (float64) to match the
--     FP64 tensors the V2 inference payloads carry.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- customers — churn-dataset billing-cycle rows + generator-assigned per-customer
-- attributes (location, region, season/weather, plan type, dollar weight)
-- ----------------------------------------------------------------------------
CREATE TABLE customers (
    id                     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "CustomerID"           TEXT            NOT NULL,
    "BillingCycleStart"    DATE            NOT NULL,
    "BillingCycleEnd"      DATE            NOT NULL,
    "PaymentDueDate"       DATE            NOT NULL,
    "LastInteractionDate"  DATE            NOT NULL,
    "PaymentStatus"        TEXT            NOT NULL,
    "PrimaryIssueType"     TEXT            NOT NULL,
    "SupportChannel"       TEXT            NOT NULL,
    "TotalBillAmount"      DOUBLE PRECISION NOT NULL,
    "Churn"                SMALLINT        NOT NULL CHECK ("Churn" IN (0, 1)),
    latitude               DOUBLE PRECISION NOT NULL,
    longitude              DOUBLE PRECISION NOT NULL,
    region                 TEXT            NOT NULL,
    season                 TEXT            NOT NULL,
    weather                TEXT            NOT NULL,
    plan_type              TEXT            NOT NULL,
    dollar_weight          DOUBLE PRECISION NOT NULL,
    "CallMinutes"          DOUBLE PRECISION NOT NULL,
    "DataUsageGB"          DOUBLE PRECISION NOT NULL,
    "SMSCount"             DOUBLE PRECISION NOT NULL,
    "InternetSessions"     DOUBLE PRECISION NOT NULL,
    "LateFee"              DOUBLE PRECISION NOT NULL,
    "DiscountsApplied"     DOUBLE PRECISION NOT NULL,
    "SupportInteractionCount" DOUBLE PRECISION NOT NULL,
    "ResolutionTimeMinutes" DOUBLE PRECISION NOT NULL,
    "SatisfactionScore"    DOUBLE PRECISION NOT NULL,
    "EscalationFlag"       DOUBLE PRECISION NOT NULL
);

-- Latest-cycle churn scoring: the row with max "BillingCycleStart" per
-- "CustomerID" (the PRD's churn-scoring rule). Non-unique on purpose: the
-- latest-cycle fetch breaks ties deterministically
-- (ORDER BY "BillingCycleStart" DESC, id ASC, one row per "CustomerID").
CREATE INDEX customers_cycle_idx ON customers ("CustomerID", "BillingCycleStart");

-- Hot filter paths for the agent's structured filters (region, plan type).
CREATE INDEX customers_region_idx ON customers (region);
CREATE INDEX customers_plan_type_idx ON customers (plan_type);

-- ----------------------------------------------------------------------------
-- transactions — original RAFM rows with the generator-added customer_id join
-- key. Model-consumed feature columns keep their source names; the fraud
-- model's published features.json is the authoritative ordered feature list.
-- ----------------------------------------------------------------------------
CREATE TABLE transactions (
    id                    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id           TEXT            NOT NULL,
    "Call_Duration"       DOUBLE PRECISION NOT NULL,
    "Data_Usage"          DOUBLE PRECISION NOT NULL,
    "Sms_Count"           INTEGER         NOT NULL,
    "Roaming_Indicator"   SMALLINT        NOT NULL CHECK ("Roaming_Indicator" IN (0, 1)),
    "MobileWallet_Use"    SMALLINT        NOT NULL CHECK ("MobileWallet_Use" IN (0, 1)),
    "Cost"                DOUBLE PRECISION NOT NULL,
    "Personal_Pin_Used"   INTEGER         NOT NULL,
    "Cellular_Location_Distance" DOUBLE PRECISION NOT NULL,
    "Avg_Call_Duration"   DOUBLE PRECISION NOT NULL,
    "Avg_Data_Usage"      DOUBLE PRECISION NOT NULL,
    "Avg_Cost"            DOUBLE PRECISION NOT NULL,
    "Plan_Type"           TEXT            NOT NULL,
    "Fraud"               SMALLINT        NOT NULL CHECK ("Fraud" IN (0, 1))
);

CREATE INDEX transactions_customer_idx ON transactions (customer_id);

-- ----------------------------------------------------------------------------
-- chat_sessions / chat_messages — agent conversation persistence owned by the
-- backend through data-api. Appends only; messages return in append order.
-- ----------------------------------------------------------------------------
CREATE TABLE chat_sessions (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE chat_messages (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id  UUID        NOT NULL REFERENCES chat_sessions (id) ON DELETE CASCADE,
    position    BIGINT      NOT NULL,
    role        TEXT        NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content     TEXT        NOT NULL,
    tool_name   TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chat_messages_session_position_unique UNIQUE (session_id, position)
);

CREATE INDEX chat_messages_session_idx ON chat_messages (session_id);

-- ----------------------------------------------------------------------------
-- scoring_runs / predictions — on-demand scoring run state and results.
-- Progress is persisted from inside the worker so a run survives a backend
-- restart as a queryable status. Writes are idempotent per
-- (run_id, model, customer_id, transaction_id).
-- transaction_id is 0 (sentinel) for customer-level predictions (churn, qoe);
-- fraud predictions always carry the real transaction id (> 0).
-- ----------------------------------------------------------------------------
CREATE TABLE scoring_runs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    status              TEXT        NOT NULL CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at          TIMESTAMPTZ,
    finished_at         TIMESTAMPTZ,
    total_customers     INTEGER     NOT NULL DEFAULT 0,
    processed_customers INTEGER     NOT NULL DEFAULT 0,
    failed_customers    INTEGER     NOT NULL DEFAULT 0,
    error               TEXT
);

CREATE TABLE predictions (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id         UUID            NOT NULL REFERENCES scoring_runs (id) ON DELETE CASCADE,
    model          TEXT            NOT NULL CHECK (model IN ('churn', 'fraud', 'qoe')),
    customer_id    TEXT            NOT NULL,
    transaction_id BIGINT          NOT NULL DEFAULT 0,
    label          TEXT            NOT NULL,
    score          DOUBLE PRECISION NOT NULL,
    created_at     TIMESTAMPTZ     NOT NULL DEFAULT now(),
    CONSTRAINT predictions_unique_row UNIQUE (run_id, model, customer_id, transaction_id),
    CONSTRAINT predictions_fraud_needs_transaction CHECK (model <> 'fraud' OR transaction_id > 0),
    CONSTRAINT predictions_customer_level_zero_tx CHECK (model = 'fraud' OR transaction_id = 0)
);

CREATE INDEX predictions_run_model_idx ON predictions (run_id, model);
CREATE INDEX predictions_run_customer_idx ON predictions (run_id, customer_id);

-- ----------------------------------------------------------------------------
-- seed_marker — data-generator idempotency marker (generator version +
-- config hash). Exactly one row (id = 1). A matching marker makes the seed
-- Job a no-op; an absent or mismatched marker triggers a single-transaction
-- reload, then the marker is updated.
-- ----------------------------------------------------------------------------
CREATE TABLE seed_marker (
    id                SMALLINT    PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    generator_version TEXT        NOT NULL,
    config_hash       TEXT        NOT NULL,
    seeded_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
