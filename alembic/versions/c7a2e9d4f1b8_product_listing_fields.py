"""product page details: highlights, specs, care, warranty

Revision ID: c7a2e9d4f1b8
Revises: b6e1f4a9c3d7
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "c7a2e9d4f1b8"
down_revision = "b6e1f4a9c3d7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("items", sa.Column("highlights", postgresql.JSONB(), nullable=True))
    op.add_column("items", sa.Column("specs", postgresql.JSONB(), nullable=True))
    op.add_column("items", sa.Column("care_instructions", sa.Text(), nullable=True))
    op.add_column("items", sa.Column("warranty", sa.Text(), nullable=True))


def downgrade() -> None:
    for name in ("warranty", "care_instructions", "specs", "highlights"):
        op.drop_column("items", name)
