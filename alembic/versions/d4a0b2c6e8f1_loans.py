"""Money borrowed and paid back, and its account in the ledger

Revision ID: d4a0b2c6e8f1
Revises: c3f9a1d7e5b2
Create Date: 2026-12-05 23:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d4a0b2c6e8f1"
down_revision: Union[str, Sequence[str], None] = "c3f9a1d7e5b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id(name="id", **kw):
    return sa.Column(name, postgresql.UUID(as_uuid=True), **kw)


def _key():
    return _id(primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _tail():
    """Method, note, who wrote it and, if ever, who undid it and why."""
    return (
        sa.Column("method", sa.String, nullable=False, server_default="cash"),
        sa.Column("note", sa.String),
        _id("created_by", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("voided_at", sa.DateTime(timezone=True)),
        _id("voided_by"),
        sa.Column("void_reason", sa.String),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["voided_by"], ["users.id"]),
    )


def upgrade() -> None:
    op.create_table(
        "loans",
        _key(),
        sa.Column("lender_name", sa.String, nullable=False),
        sa.Column("taken_on", sa.Date, nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("source", sa.String, nullable=False, server_default="relative"),
        sa.Column("interest_type", sa.String, nullable=False, server_default="none"),
        sa.Column("rate", sa.Numeric(8, 3), nullable=False, server_default="0"),
        sa.Column(
            "rate_basis", sa.String, nullable=False, server_default="per_100_month"
        ),
        sa.Column("compound_every", sa.Integer, nullable=False, server_default="12"),
        sa.Column("months", sa.Integer),
        sa.Column("gold_grams", sa.Numeric(10, 3)),
        sa.Column("reference", sa.String),
        *_tail(),
        sa.CheckConstraint("amount > 0", name="ck_loan_amount"),
        sa.CheckConstraint(
            "source IN ('relative', 'friend', 'gold', 'bank', 'finance', 'other')",
            name="ck_loan_source",
        ),
        sa.CheckConstraint(
            "interest_type IN ('none', 'simple', 'compound')", name="ck_loan_interest"
        ),
        sa.CheckConstraint(
            "rate_basis IN ('per_100_month', 'percent_year')", name="ck_loan_basis"
        ),
        sa.CheckConstraint("rate >= 0 AND compound_every > 0", name="ck_loan_rate"),
    )
    op.create_index("ix_loans_taken_on", "loans", ["taken_on"])
    op.create_table(
        "loan_repayments",
        _key(),
        _id("loan_id", nullable=False),
        sa.Column("paid_on", sa.Date, nullable=False),
        sa.Column("principal", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("interest", sa.Numeric(12, 2), nullable=False, server_default="0"),
        _id("expense_id"),
        *_tail(),
        sa.ForeignKeyConstraint(["loan_id"], ["loans.id"]),
        sa.ForeignKeyConstraint(["expense_id"], ["expenses.id"]),
        sa.CheckConstraint(
            "principal >= 0 AND interest >= 0 AND principal + interest > 0",
            name="ck_loan_repayment_amounts",
        ),
    )
    op.create_index("ix_loan_repayments_loan_id", "loan_repayments", ["loan_id"])
    op.create_index("ix_loan_repayments_paid_on", "loan_repayments", ["paid_on"])
    op.execute(
        "INSERT INTO finance_accounts (code, name, type, normal_side, created_at) "
        "VALUES ('2400', 'Loans to repay', 'liability', 'credit', timezone('utc', now())) "
        "ON CONFLICT (code) DO NOTHING"
    )


def downgrade() -> None:
    # the ledger account stays: it may already hold entries, which are never deleted
    op.drop_table("loan_repayments")
    op.drop_table("loans")
