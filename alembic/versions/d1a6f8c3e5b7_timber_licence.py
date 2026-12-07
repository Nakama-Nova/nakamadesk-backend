"""a timber yard's licence number, for its forest register

Revision ID: d1a6f8c3e5b7
Revises: c9e5b7d1f3a6
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d1a6f8c3e5b7"
down_revision: Union[str, Sequence[str], None] = "c9e5b7d1f3a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("plant_units", sa.Column("timber_licence_no", sa.String()))


def downgrade() -> None:
    op.drop_column("plant_units", "timber_licence_no")
