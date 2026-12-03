"""Add order_counters

Revision ID: e7c1a9d4b2f6
Revises: bc23de45fa67
Create Date: 2026-12-03 12:00:00.000000

Order numbers came from counting the year's orders, so deleting one made the next
number collide with an order that still existed. They now come from a per-year
counter. No seeding: the counter starts above the highest number already used.
Additive only.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "e7c1a9d4b2f6"
down_revision: Union[str, Sequence[str], None] = "bc23de45fa67"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "order_counters",
        sa.Column("year", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("last_no", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("year"),
    )


def downgrade() -> None:
    op.drop_table("order_counters")
