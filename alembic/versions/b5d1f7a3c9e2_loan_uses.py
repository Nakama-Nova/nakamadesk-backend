"""Where each loan's money was used

Revision ID: b5d1f7a3c9e2
Revises: c4e8a2b6d0f1
Create Date: 2026-12-14 10:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b5d1f7a3c9e2"
down_revision: Union[str, Sequence[str], None] = "c4e8a2b6d0f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id(name="id", **kw):
    return sa.Column(name, postgresql.UUID(as_uuid=True), **kw)


def upgrade() -> None:
    op.create_table(
        "loan_uses",
        _id(primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _id("loan_id", nullable=False),
        sa.Column("used_on", sa.Date, nullable=False),
        sa.Column("area", sa.String, nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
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
        sa.ForeignKeyConstraint(["loan_id"], ["loans.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["voided_by"], ["users.id"]),
        sa.CheckConstraint("amount > 0", name="ck_loan_use_amount"),
        sa.CheckConstraint(
            "area IN ('demolition', 'timber', 'carving', 'furniture', 'other')",
            name="ck_loan_use_area",
        ),
    )
    op.create_index("ix_loan_uses_loan_id", "loan_uses", ["loan_id"])


def downgrade() -> None:
    op.drop_table("loan_uses")
