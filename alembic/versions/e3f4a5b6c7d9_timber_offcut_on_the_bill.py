"""the offcut lot a timber bill line left behind

Revision ID: e3f4a5b6c7d9
Revises: d2f3a4b5c6e8
Create Date: 2026-12-02 20:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "e3f4a5b6c7d9"
down_revision: Union[str, Sequence[str], None] = "d2f3a4b5c6e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sale_items",
        sa.Column(
            "timber_offcut_lot_id", UUID, sa.ForeignKey("timber_lots.id"), nullable=True
        ),
    )


def downgrade() -> None:
    op.drop_column("sale_items", "timber_offcut_lot_id")
