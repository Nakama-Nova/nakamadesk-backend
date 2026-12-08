"""online payments through Razorpay

Revision ID: a4d9c2e7f1b8
Revises: f3c8a1d5b9e2
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "a4d9c2e7f1b8"
down_revision = "f3c8a1d5b9e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payment_gateway",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("key_id", sa.String(64)),
        sa.Column("key_secret_enc", sa.String()),
        sa.Column("webhook_secret_enc", sa.String()),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "online_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("gateway_order_id", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "order_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("payment_id", sa.String(64), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_online_payments_order_id", "online_payments", ["order_id"])


def downgrade() -> None:
    op.drop_table("online_payments")
    op.drop_table("payment_gateway")
