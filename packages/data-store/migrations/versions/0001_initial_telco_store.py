"""initial telco store

Revision ID: 0001
Revises:
Create Date: 2026-11-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("dollar_weight", sa.Numeric(14, 2), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("region", sa.String(length=64), nullable=False),
        sa.Column("season", sa.String(length=64), nullable=False),
        sa.Column("weather", sa.String(length=64), nullable=False),
        sa.Column("plan_type", sa.String(length=64), nullable=False),
        sa.Column("latest_billing_cycle_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latest_total_bill_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("latest_has_churned", sa.Boolean(), nullable=False),
        sa.Column("source_payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("customer_id"),
    )
    op.create_table(
        "billing_cycles",
        sa.Column("source_row_number", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("billing_cycle_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("total_bill_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("has_churned", sa.Boolean(), nullable=False),
        sa.Column("source_payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("source_row_number"),
        sa.UniqueConstraint("customer_id", "source_row_number"),
    )
    op.create_table(
        "qoe_locations",
        sa.Column("source_row_number", sa.Integer(), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("qoe_score", sa.Float(), nullable=False),
        sa.Column("season", sa.String(length=64), nullable=False),
        sa.Column("weather", sa.String(length=64), nullable=False),
        sa.Column("source_payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("source_row_number"),
    )
    op.create_table(
        "transactions",
        sa.Column("transaction_id", sa.String(length=32), nullable=False),
        sa.Column("source_row_number", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("call_duration", sa.Float(), nullable=False),
        sa.Column("data_usage", sa.Float(), nullable=False),
        sa.Column("sms_count", sa.Integer(), nullable=False),
        sa.Column("roaming_indicator", sa.Boolean(), nullable=False),
        sa.Column("mobile_wallet_use", sa.Boolean(), nullable=False),
        sa.Column("plan_type", sa.String(length=64), nullable=False),
        sa.Column("cost", sa.Float(), nullable=False),
        sa.Column("cellular_location_distance", sa.Float(), nullable=False),
        sa.Column("personal_pin_used", sa.Boolean(), nullable=False),
        sa.Column("avg_call_duration", sa.Float(), nullable=False),
        sa.Column("avg_data_usage", sa.Float(), nullable=False),
        sa.Column("avg_cost", sa.Float(), nullable=False),
        sa.Column("fraud", sa.Boolean(), nullable=False),
        sa.Column("source_payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("transaction_id"),
        sa.UniqueConstraint("customer_id", "transaction_id"),
    )
    op.create_index(
        op.f("ix_transactions_source_row_number"),
        "transactions",
        ["source_row_number"],
        unique=True,
    )
    op.create_table(
        "seed_runs",
        sa.Column("run_key", sa.Text(), nullable=False),
        sa.Column("profile", sa.String(length=16), nullable=False),
        sa.Column("random_seed", sa.Integer(), nullable=False),
        sa.Column("qoe_churn_coupling", sa.Float(), nullable=False),
        sa.Column("customer_count", sa.Integer(), nullable=False),
        sa.Column("billing_cycle_count", sa.Integer(), nullable=False),
        sa.Column("qoe_location_count", sa.Integer(), nullable=False),
        sa.Column("transaction_count", sa.Integer(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("run_key"),
    )
    op.execute(
        """
        CREATE VIEW latest_customer_cycles AS
        SELECT customer_id, billing_cycle_start, total_bill_amount, has_churned, source_row_number
        FROM (
            SELECT billing_cycles.*,
                   ROW_NUMBER() OVER (
                       PARTITION BY customer_id
                       ORDER BY billing_cycle_start DESC, source_row_number DESC
                   ) AS cycle_rank
            FROM billing_cycles
        ) ranked_cycles
        WHERE cycle_rank = 1
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS latest_customer_cycles")
    op.drop_table("transactions")
    op.drop_table("qoe_locations")
    op.drop_table("billing_cycles")
    op.drop_table("seed_runs")
    op.drop_table("customers")
