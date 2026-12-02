"""recovered items: into the timber depot, and sold on a counter bill

Revision ID: ab12cd34ef56
Revises: f9e0a1b2c3d5
Create Date: 2026-12-03 12:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "ab12cd34ef56"
down_revision: Union[str, Sequence[str], None] = "f9e0a1b2c3d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = "state IN ('at_site', 'in_yard', 'sold', 'used', 'written_off')"
NEW = "state IN ('at_site', 'in_yard', 'in_depot', 'sold', 'used', 'written_off')"


def upgrade() -> None:
    op.add_column(
        "demo_recovered",
        sa.Column(
            "timber_lot_id", UUID, sa.ForeignKey("timber_lots.id"), nullable=True
        ),
    )
    op.add_column(
        "demo_recovered", sa.Column("state_before", sa.String(), nullable=True)
    )
    op.drop_constraint("ck_demo_rec_state", "demo_recovered", type_="check")
    op.create_check_constraint("ck_demo_rec_state", "demo_recovered", NEW)
    op.add_column(
        "sale_items",
        sa.Column(
            "demo_item_id", UUID, sa.ForeignKey("demo_recovered.id"), nullable=True
        ),
    )
    op.add_column("sale_items", sa.Column("demo_qty", sa.Numeric(12, 3), nullable=True))
    op.create_index("ix_sale_items_demo_item_id", "sale_items", ["demo_item_id"])


def downgrade() -> None:
    op.drop_index("ix_sale_items_demo_item_id", table_name="sale_items")
    op.drop_column("sale_items", "demo_qty")
    op.drop_column("sale_items", "demo_item_id")
    op.execute("UPDATE demo_recovered SET state = 'in_yard' WHERE state = 'in_depot'")
    op.drop_constraint("ck_demo_rec_state", "demo_recovered", type_="check")
    op.create_check_constraint("ck_demo_rec_state", "demo_recovered", OLD)
    op.drop_column("demo_recovered", "state_before")
    op.drop_column("demo_recovered", "timber_lot_id")
