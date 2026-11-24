"""initial telco store

Revision ID: 0001
Revises:
Create Date: 2026-11-25
"""

from __future__ import annotations

from alembic import op

from telco_data_store.models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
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
    Base.metadata.drop_all(bind=op.get_bind())
