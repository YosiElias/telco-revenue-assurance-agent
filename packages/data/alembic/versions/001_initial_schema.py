"""Initial application schema.

Revision ID: 001
Revises:
Create Date: 2026-12-08

The whole application schema per contracts/schema.sql (revision 001, the
shipped head): customers (billing-cycle grain), transactions, chat_sessions,
chat_messages, scoring_runs, predictions, seed_marker. Column names, types,
nullability, defaults, checks, unique constraints, foreign keys and indexes
are the contract's verbatim; tests/test_schema_parity.py fails on any drift
between this file, the ORM models and the contract.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None

# BIGINT identity on PostgreSQL; INTEGER rowid alias on sqlite (tests).
bigint_id = sa.BigInteger().with_variant(sa.Integer, "sqlite")


def upgrade() -> None:
    """Create every table and index of contracts/schema.sql revision 001."""
    op.create_table(
        "customers",
        sa.Column("id", bigint_id, sa.Identity(always=True), primary_key=True),
        sa.Column("CustomerID", sa.Text(), nullable=False),
        sa.Column("BillingCycleStart", sa.Date(), nullable=False),
        sa.Column("BillingCycleEnd", sa.Date(), nullable=False),
        sa.Column("PaymentDueDate", sa.Date(), nullable=False),
        sa.Column("LastInteractionDate", sa.Date(), nullable=False),
        sa.Column("PaymentStatus", sa.Text(), nullable=False),
        sa.Column("PrimaryIssueType", sa.Text(), nullable=False),
        sa.Column("SupportChannel", sa.Text(), nullable=False),
        sa.Column("TotalBillAmount", sa.Double(), nullable=False),
        sa.Column(
            "Churn",
            sa.SmallInteger(),
            sa.CheckConstraint('"Churn" IN (0, 1)'),
            nullable=False,
        ),
        sa.Column("latitude", sa.Double(), nullable=False),
        sa.Column("longitude", sa.Double(), nullable=False),
        sa.Column("region", sa.Text(), nullable=False),
        sa.Column("season", sa.Text(), nullable=False),
        sa.Column("weather", sa.Text(), nullable=False),
        sa.Column("plan_type", sa.Text(), nullable=False),
        sa.Column("dollar_weight", sa.Double(), nullable=False),
    )
    op.create_index("customers_cycle_idx", "customers", ["CustomerID", "BillingCycleStart"])
    op.create_index("customers_region_idx", "customers", ["region"])
    op.create_index("customers_plan_type_idx", "customers", ["plan_type"])

    op.create_table(
        "transactions",
        sa.Column("id", bigint_id, sa.Identity(always=True), primary_key=True),
        sa.Column("customer_id", sa.Text(), nullable=False),
        sa.Column("Call_Duration", sa.Double(), nullable=False),
        sa.Column("Data_Usage", sa.Double(), nullable=False),
        sa.Column("Sms_Count", sa.Integer(), nullable=False),
        sa.Column(
            "Roaming_Indicator",
            sa.SmallInteger(),
            sa.CheckConstraint('"Roaming_Indicator" IN (0, 1)'),
            nullable=False,
        ),
        sa.Column(
            "Mobile_Wallet_Use",
            sa.SmallInteger(),
            sa.CheckConstraint('"Mobile_Wallet_Use" IN (0, 1)'),
            nullable=False,
        ),
        sa.Column("Cost", sa.Double(), nullable=False),
        sa.Column("Pin_Issues", sa.Integer(), nullable=False),
        sa.Column("Location_Distance", sa.Double(), nullable=False),
        sa.Column("Avg_Call_Duration", sa.Double(), nullable=False),
        sa.Column("Avg_Data_Usage", sa.Double(), nullable=False),
        sa.Column("Avg_Cost", sa.Double(), nullable=False),
        sa.Column("Plan_Type", sa.Text(), nullable=False),
        sa.Column(
            "Fraud",
            sa.SmallInteger(),
            sa.CheckConstraint('"Fraud" IN (0, 1)'),
            nullable=False,
        ),
    )
    op.create_index("transactions_customer_idx", "transactions", ["customer_id"])

    op.create_table(
        "chat_sessions",
        sa.Column(
            "id",
            sa.Uuid(),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_table(
        "chat_messages",
        sa.Column(
            "id",
            sa.Uuid(),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.BigInteger(), nullable=False),
        sa.Column(
            "role",
            sa.Text(),
            sa.CheckConstraint("role IN ('user', 'assistant', 'tool')"),
            nullable=False,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("session_id", "position", name="chat_messages_session_position_unique"),
    )
    op.create_index("chat_messages_session_idx", "chat_messages", ["session_id"])

    op.create_table(
        "scoring_runs",
        sa.Column(
            "id",
            sa.Uuid(),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "status",
            sa.Text(),
            sa.CheckConstraint("status IN ('pending', 'processing', 'completed', 'failed')"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_customers", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "processed_customers",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "failed_customers",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
    )

    op.create_table(
        "predictions",
        sa.Column(
            "id",
            sa.Uuid(),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "run_id",
            sa.Uuid(),
            sa.ForeignKey("scoring_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "model",
            sa.Text(),
            sa.CheckConstraint("model IN ('churn', 'fraud', 'qoe')"),
            nullable=False,
        ),
        sa.Column("customer_id", sa.Text(), nullable=False),
        sa.Column(
            "transaction_id",
            sa.BigInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("score", sa.Double(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "run_id",
            "model",
            "customer_id",
            "transaction_id",
            name="predictions_unique_row",
        ),
        sa.CheckConstraint(
            "model <> 'fraud' OR transaction_id > 0",
            name="predictions_fraud_needs_transaction",
        ),
        sa.CheckConstraint(
            "model = 'fraud' OR transaction_id = 0",
            name="predictions_customer_level_zero_tx",
        ),
    )
    op.create_index("predictions_run_model_idx", "predictions", ["run_id", "model"])
    op.create_index("predictions_run_customer_idx", "predictions", ["run_id", "customer_id"])

    op.create_table(
        "seed_marker",
        sa.Column(
            "id",
            sa.SmallInteger(),
            sa.CheckConstraint("id = 1"),
            primary_key=True,
            server_default=sa.text("1"),
        ),
        sa.Column("generator_version", sa.Text(), nullable=False),
        sa.Column("config_hash", sa.Text(), nullable=False),
        sa.Column(
            "seeded_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Drop everything revision 001 created, in reverse dependency order."""
    op.drop_table("seed_marker")
    op.drop_index("predictions_run_customer_idx", table_name="predictions")
    op.drop_index("predictions_run_model_idx", table_name="predictions")
    op.drop_table("predictions")
    op.drop_table("scoring_runs")
    op.drop_index("chat_messages_session_idx", table_name="chat_messages")
    op.drop_table("chat_messages")
    op.drop_table("chat_sessions")
    op.drop_index("transactions_customer_idx", table_name="transactions")
    op.drop_table("transactions")
    op.drop_index("customers_plan_type_idx", table_name="customers")
    op.drop_index("customers_region_idx", table_name="customers")
    op.drop_index("customers_cycle_idx", table_name="customers")
    op.drop_table("customers")
