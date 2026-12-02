"""timber lines on a bill: lot, unit, billed quantity, charge; sale movements in the ledger

Revision ID: c2d3e4f5a6b7
Revises: b1c2d3e4f5a6
Create Date: 2026-12-02 12:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "c2d3e4f5a6b7"
down_revision: Union[str, Sequence[str], None] = "b1c2d3e4f5a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = "kind IN ('receive', 'move', 'issue', 'adjust', 'write_off', 'seasoning')"
NEW = (
    "kind IN ('receive', 'move', 'issue', 'adjust', 'write_off', 'seasoning', "
    "'sale', 'sale_return')"
)


def upgrade() -> None:
    op.add_column(
        "sale_items",
        sa.Column(
            "timber_lot_id", UUID, sa.ForeignKey("timber_lots.id"), nullable=True
        ),
    )
    op.add_column("sale_items", sa.Column("timber_unit", sa.String(), nullable=True))
    op.add_column(
        "sale_items", sa.Column("timber_qty", sa.Numeric(12, 3), nullable=True)
    )
    op.add_column(
        "sale_items", sa.Column("timber_charge", sa.Numeric(10, 2), nullable=True)
    )
    op.add_column(
        "sale_items", sa.Column("timber_cft", sa.Numeric(12, 3), nullable=True)
    )
    op.create_index("ix_sale_items_timber_lot_id", "sale_items", ["timber_lot_id"])
    op.drop_constraint("ck_timber_movements_kind", "timber_movements", type_="check")
    op.create_check_constraint("ck_timber_movements_kind", "timber_movements", NEW)


def downgrade() -> None:
    op.drop_constraint("ck_timber_movements_kind", "timber_movements", type_="check")
    op.execute("DELETE FROM timber_movements WHERE kind IN ('sale', 'sale_return')")
    op.create_check_constraint("ck_timber_movements_kind", "timber_movements", OLD)
    op.drop_index("ix_sale_items_timber_lot_id", table_name="sale_items")
    for col in (
        "timber_cft",
        "timber_charge",
        "timber_qty",
        "timber_unit",
        "timber_lot_id",
    ):
        op.drop_column("sale_items", col)
