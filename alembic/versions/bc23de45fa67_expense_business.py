"""expenses: which business they belong to

Revision ID: bc23de45fa67
Revises: ab12cd34ef56
Create Date: 2026-12-03 14:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "bc23de45fa67"
down_revision: Union[str, Sequence[str], None] = "ab12cd34ef56"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("expenses", sa.Column("business", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("expenses", "business")
