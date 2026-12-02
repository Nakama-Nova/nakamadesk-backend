"""casual labour (coolies): workers, days, payments, and their actions

Revision ID: a5b6c7d8e0f1
Revises: f4a5b6c7d8e0
Create Date: 2026-12-02 23:00:00.000000

The labour:casual:* actions go to the manager (the owner has * already). Safe to run twice.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "a5b6c7d8e0f1"
down_revision: Union[str, Sequence[str], None] = "f4a5b6c7d8e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ACTIONS = [
    "labour:casual:read",
    "labour:casual:mark",
    "labour:casual:write",
    "labour:casual:pay",
]
GEN = sa.text("gen_random_uuid()")


def _id():
    return sa.Column("id", UUID, primary_key=True, server_default=GEN)


def _ref(name, target, nullable=False):
    return sa.Column(name, UUID, sa.ForeignKey(target), nullable=nullable)


def _stamp(name, nullable=False):
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=None if nullable else sa.text("now()"),
    )


def upgrade() -> None:
    op.create_table(
        "casual_workers",
        _id(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("phone", sa.String(), nullable=True),
        _ref("place_id", "plant_units.id"),
        sa.Column("day_rate", sa.Numeric(10, 2), nullable=False),
        sa.Column("pay_cycle", sa.String(), nullable=False, server_default="daily"),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column("notes", sa.String(), nullable=True),
        _ref("created_by", "users.id"),
        _stamp("created_at"),
        sa.CheckConstraint("pay_cycle IN ('daily', 'weekly')", name="ck_casual_cycle"),
    )
    op.create_index("ix_casual_workers_place_id", "casual_workers", ["place_id"])
    op.create_table(
        "casual_payments",
        _id(),
        _ref("worker_id", "casual_workers.id"),
        _ref("place_id", "plant_units.id"),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("from_date", sa.Date(), nullable=False),
        sa.Column("upto", sa.Date(), nullable=False),
        sa.Column("days", sa.Numeric(6, 2), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        _ref("expense_id", "expenses.id"),
        _ref("till_session_id", "till_sessions.id", nullable=True),
        _ref("paid_by", "users.id"),
        _stamp("created_at"),
        _stamp("voided_at", nullable=True),
        _ref("voided_by", "users.id", nullable=True),
        sa.Column("void_reason", sa.String(), nullable=True),
        sa.CheckConstraint(
            "method IN ('cash', 'upi', 'bank')", name="ck_casual_method"
        ),
    )
    op.create_index("ix_casual_payments_worker_id", "casual_payments", ["worker_id"])
    op.create_table(
        "casual_days",
        _id(),
        _ref("worker_id", "casual_workers.id"),
        sa.Column("work_date", sa.Date(), nullable=False),
        _ref("place_id", "plant_units.id"),
        sa.Column("portion", sa.Numeric(4, 2), nullable=False),
        sa.Column("rate", sa.Numeric(10, 2), nullable=False),
        sa.Column("extra", sa.Numeric(10, 2), nullable=False, server_default="0"),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("note", sa.String(), nullable=True),
        _ref("marked_by", "users.id"),
        _ref("payment_id", "casual_payments.id", nullable=True),
        sa.UniqueConstraint("worker_id", "work_date", "place_id", name="uq_casual_day"),
        sa.CheckConstraint("portion > 0 AND portion <= 2", name="ck_casual_portion"),
    )
    for col in ("worker_id", "work_date", "payment_id"):
        op.create_index(f"ix_casual_days_{col}", "casual_days", [col])

    bind = op.get_bind()
    row = bind.execute(
        sa.text("SELECT id, document FROM iam_policies WHERE name = 'manager-default'")
    ).first()
    if row:
        doc = (
            row.document if isinstance(row.document, dict) else json.loads(row.document)
        )
        stmts = doc.setdefault("statements", [])
        if not stmts:
            stmts.append({"effect": "Allow", "actions": [], "resources": ["*"]})
        have = stmts[0]["actions"]
        have += [a for a in ACTIONS if a not in have]
        bind.execute(
            sa.text(
                "UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"
            ),
            {"d": json.dumps(doc), "i": row.id},
        )


def downgrade() -> None:
    op.drop_table("casual_days")
    op.drop_table("casual_payments")
    op.drop_table("casual_workers")
