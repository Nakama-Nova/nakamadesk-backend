"""timber lots remember the log they were sawn from

Revision ID: f6c2e4a8b0d3
Revises: b8e4f6a0c2d5
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f6c2e4a8b0d3"
down_revision: Union[str, Sequence[str], None] = "b8e4f6a0c2d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "timber_lots",
        sa.Column("source_lot_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_timber_lots_source_lot_id",
        "timber_lots",
        "timber_lots",
        ["source_lot_id"],
        ["id"],
    )
    op.create_index("ix_timber_lots_source_lot_id", "timber_lots", ["source_lot_id"])


def downgrade() -> None:
    op.drop_index("ix_timber_lots_source_lot_id", table_name="timber_lots")
    op.drop_constraint(
        "fk_timber_lots_source_lot_id", "timber_lots", type_="foreignkey"
    )
    op.drop_column("timber_lots", "source_lot_id")
