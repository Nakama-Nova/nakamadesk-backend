"""each bill line keeps its part of the discount, before GST

Revision ID: f3c8a1d5b9e2
Revises: f4c8a1e6b3d9
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3c8a1d5b9e2"
down_revision: Union[str, Sequence[str], None] = "f4c8a1e6b3d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # empty on every bill already made: they keep their figures as issued
    op.add_column("sale_items", sa.Column("discount", sa.Numeric(10, 2), nullable=True))


def downgrade() -> None:
    op.drop_column("sale_items", "discount")
