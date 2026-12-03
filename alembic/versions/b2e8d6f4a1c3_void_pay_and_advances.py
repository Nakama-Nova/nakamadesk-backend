"""Pay-outs and staff advances can be voided

Revision ID: b2e8d6f4a1c3
Revises: a1d9c7e5b3f2
Create Date: 2026-12-03 22:00:00.000000

A voided row stays, with who voided it, when and why. Only the owner may void.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b2e8d6f4a1c3"
down_revision: Union[str, Sequence[str], None] = "a1d9c7e5b3f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("payroll_payments", "worker_advances")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("voided_at", sa.DateTime(timezone=True)))
        op.add_column(table, sa.Column("voided_by", postgresql.UUID(as_uuid=True)))
        op.add_column(table, sa.Column("void_reason", sa.String()))
        op.create_foreign_key(
            f"{table}_voided_by_fkey",
            table,
            "users",
            ["voided_by"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    for table in TABLES:
        op.drop_constraint(f"{table}_voided_by_fkey", table, type_="foreignkey")
        for column in ("void_reason", "voided_by", "voided_at"):
            op.drop_column(table, column)
