"""The place that took each order payment, so its till counts it

Additive only, so the old code keeps working during a deploy: one nullable column.
Payments already recorded stay empty: nothing says which drawer they went into.

Revision ID: c6e2a8f4d1b7
Revises: b5d1f7a3c9e2
Create Date: 2026-12-14 19:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "c6e2a8f4d1b7"
down_revision: Union[str, Sequence[str], None] = "b5d1f7a3c9e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("order_payments", sa.Column("location_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_order_payments_location_id",
        "order_payments",
        "plant_units",
        ["location_id"],
        ["id"],
    )
    op.create_index("ix_order_payments_location_id", "order_payments", ["location_id"])


def downgrade() -> None:
    op.drop_index("ix_order_payments_location_id", table_name="order_payments")
    op.drop_constraint(
        "fk_order_payments_location_id", "order_payments", type_="foreignkey"
    )
    op.drop_column("order_payments", "location_id")
