"""managed trading: user consent table and trade_orders.managed_by

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-04
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "managed_consents",
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("demo", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("real", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("max_stake", sa.Numeric(18, 2), nullable=False, server_default="5"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("trade_orders", sa.Column("managed_by", sa.BigInteger, nullable=True))
    op.create_index("ix_trade_orders_managed_pending", "trade_orders", ["managed_by", "status"])


def downgrade() -> None:
    op.drop_index("ix_trade_orders_managed_pending", table_name="trade_orders")
    op.drop_column("trade_orders", "managed_by")
    op.drop_table("managed_consents")
