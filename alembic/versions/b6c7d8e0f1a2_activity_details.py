"""activity log: the fields sent with each change

Revision ID: b6c7d8e0f1a2
Revises: a5b6c7d8e0f1
Create Date: 2026-12-02 23:30:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "b6c7d8e0f1a2"
down_revision: Union[str, Sequence[str], None] = "a5b6c7d8e0f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("activity_log", sa.Column("details", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("activity_log", "details")
