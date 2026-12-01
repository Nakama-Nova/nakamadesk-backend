"""users.paid_without_attendance: weekly/monthly pay in full with no attendance marked

Revision ID: b1c2d3e4f5a6
Revises: a9c0d1e2f3b5
Create Date: 2026-12-02 10:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b1c2d3e4f5a6"
down_revision: Union[str, Sequence[str], None] = "a9c0d1e2f3b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "paid_without_attendance",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "paid_without_attendance")
