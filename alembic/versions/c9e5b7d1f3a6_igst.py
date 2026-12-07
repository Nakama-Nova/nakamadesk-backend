"""IGST on sales to another state

Revision ID: c9e5b7d1f3a6
Revises: b8d4a6c0e2f5
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "c9e5b7d1f3a6"
down_revision: Union[str, Sequence[str], None] = "b8d4a6c0e2f5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sales", sa.Column("place_of_supply", sa.String(), nullable=True))
    op.add_column(
        "sale_items",
        sa.Column("igst_amount", sa.Numeric(10, 2), server_default="0", nullable=True),
    )
    op.add_column(
        "sale_return_items",
        sa.Column("igst_amount", sa.Numeric(12, 2), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("sale_return_items", "igst_amount")
    op.drop_column("sale_items", "igst_amount")
    op.drop_column("sales", "place_of_supply")
