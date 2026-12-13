"""Supplier payments: what was paid against each purchase, when and how

Revision ID: c4e8a2b6d0f1
Revises: f7a1c9d3e5b8
Create Date: 2026-12-13 10:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c4e8a2b6d0f1"
down_revision: Union[str, Sequence[str], None] = "f7a1c9d3e5b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    uid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "supplier_payments",
        sa.Column(
            "id", uid, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("purchase_id", uid, sa.ForeignKey("purchases.id"), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("method", sa.String(), nullable=False, server_default="cash"),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("created_by", uid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("voided_at", sa.DateTime(), nullable=True),
        sa.Column("voided_by", uid, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("void_reason", sa.String(), nullable=True),
        sa.CheckConstraint("amount > 0", name="ck_supplier_payment_amount"),
    )
    op.create_index(
        "ix_supplier_payments_purchase_id", "supplier_payments", ["purchase_id"]
    )
    op.create_index("ix_supplier_payments_paid_on", "supplier_payments", ["paid_on"])


def downgrade() -> None:
    op.drop_table("supplier_payments")
