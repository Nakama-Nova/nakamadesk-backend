"""a counter bill paid through a Razorpay payment link

Revision ID: b5e1f3a8c2d7
Revises: a4d9c2e7f1b8
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "b5e1f3a8c2d7"
down_revision = "a4d9c2e7f1b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("online_payments", "order_id", nullable=True)
    op.add_column(
        "online_payments", sa.Column("sale_id", postgresql.UUID(as_uuid=True))
    )
    op.add_column(
        "online_payments", sa.Column("created_by", postgresql.UUID(as_uuid=True))
    )
    op.create_foreign_key(
        "online_payments_sale_id_fkey",
        "online_payments",
        "sales",
        ["sale_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.execute("DELETE FROM online_payments WHERE order_id IS NULL")
    op.drop_constraint("online_payments_sale_id_fkey", "online_payments")
    op.drop_column("online_payments", "created_by")
    op.drop_column("online_payments", "sale_id")
    op.alter_column("online_payments", "order_id", nullable=False)
