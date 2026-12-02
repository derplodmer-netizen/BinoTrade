"""broker_accounts.deposits_total_cents: lifetime deposit sum baseline for the tiered token bonus

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("broker_accounts", sa.Column("deposits_total_cents", sa.BigInteger, nullable=True))


def downgrade() -> None:
    op.drop_column("broker_accounts", "deposits_total_cents")
