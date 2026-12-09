"""Churn model features on customers; fraud columns back to source names.

Revision ID: 002
Revises: 001
Create Date: 2026-12-09

Two changes, one revision (contracts/schema.sql revision 002):

* ``customers`` gains the churn model's remaining ten trained-on features
  (``CallMinutes`` ... ``EscalationFlag``), DOUBLE PRECISION per the
  ML-consumed-float64 rule, in the serving artifact's features.json order.
  The columns are added ``NOT NULL`` with a transient ``DEFAULT 0`` so the
  statement applies to an already-populated store (PostgreSQL fills existing
  rows with the default; the generator-version bump makes the seed Job
  reload the store with the real values immediately after); the default is
  then dropped so the final shape carries no default, exactly as the
  contract declares.
* ``transactions`` renames the three RAFM columns back to their
  source-experiment names (``MobileWallet_Use``, ``Personal_Pin_Used``,
  ``Cellular_Location_Distance``), honoring the schema's naming rule: the
  fraud artifact's features.json and the vendored experiment use these
  names, and the previous renamed forms inserted a translation layer into
  the prediction path.

Both blocks run through ``batch_alter_table`` so the same revision applies
on PostgreSQL (direct ALTERs) and on the sqlite test path (table rebuild) —
the schema-parity suite executes this chain on both.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "002"
down_revision: str | None = "001"
branch_labels: str | None = None
depends_on: str | None = None

#: The churn model's trained-on features missing from revision 001, in the
#: serving artifact's features.json order (all ML-consumed numerics, all
#: DOUBLE PRECISION).
CHURN_FEATURE_COLUMNS: tuple[str, ...] = (
    "CallMinutes",
    "DataUsageGB",
    "SMSCount",
    "InternetSessions",
    "LateFee",
    "DiscountsApplied",
    "SupportInteractionCount",
    "ResolutionTimeMinutes",
    "SatisfactionScore",
    "EscalationFlag",
)

#: The fraud store columns renamed back to their source-experiment names.
FRAUD_SOURCE_NAMES: tuple[tuple[str, str], ...] = (
    ("Mobile_Wallet_Use", "MobileWallet_Use"),
    ("Pin_Issues", "Personal_Pin_Used"),
    ("Location_Distance", "Cellular_Location_Distance"),
)

#: The unnamed CHECK constraints each table carries (schema.sql, verbatim).
#: ``batch_alter_table`` rebuilds tables on sqlite and omits unnamed
#: reflected CHECKs, so they are re-declared here to survive the rebuild
#: unchanged. On PostgreSQL the operations apply directly and these are
#: unused. The transactions checks use the post-revision (source) names.
CUSTOMER_CHECKS = (sa.CheckConstraint('"Churn" IN (0, 1)'),)
TRANSACTION_CHECKS = (
    sa.CheckConstraint('"Roaming_Indicator" IN (0, 1)'),
    sa.CheckConstraint('"MobileWallet_Use" IN (0, 1)'),
    sa.CheckConstraint('"Fraud" IN (0, 1)'),
)
#: The same constraints under revision 001's (renamed) column names — the
#: downgraded shape.
TRANSACTION_CHECKS_001 = (
    sa.CheckConstraint('"Roaming_Indicator" IN (0, 1)'),
    sa.CheckConstraint('"Mobile_Wallet_Use" IN (0, 1)'),
    sa.CheckConstraint('"Fraud" IN (0, 1)'),
)


def upgrade() -> None:
    """Apply revision 002: extend customers, rename fraud columns."""
    with op.batch_alter_table("customers", table_args=CUSTOMER_CHECKS) as batch:
        for name in CHURN_FEATURE_COLUMNS:
            batch.add_column(
                sa.Column(name, sa.Double(), nullable=False, server_default=sa.text("0"))
            )
            batch.alter_column(name, server_default=None)
    with op.batch_alter_table("transactions", table_args=TRANSACTION_CHECKS) as batch:
        for old_name, new_name in FRAUD_SOURCE_NAMES:
            batch.alter_column(old_name, new_column_name=new_name)


def downgrade() -> None:
    """Revert to revision 001's shape (drops the churn feature values)."""
    with op.batch_alter_table("transactions", table_args=TRANSACTION_CHECKS_001) as batch:
        for old_name, new_name in reversed(FRAUD_SOURCE_NAMES):
            batch.alter_column(new_name, new_column_name=old_name)
    with op.batch_alter_table("customers", table_args=CUSTOMER_CHECKS) as batch:
        for name in CHURN_FEATURE_COLUMNS:
            batch.drop_column(name)
