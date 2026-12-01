"""A place can insist on an open till before it sells

Revision ID: a9c0d1e2f3b5
Revises: f8b9c0d1e2a4
Create Date: 2026-12-02 10:00:00.000000

plant_units.require_till, off for every existing place, so no counter changes until an
owner switches it on.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "a9c0d1e2f3b5"
down_revision: Union[str, Sequence[str], None] = "f8b9c0d1e2a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "plant_units",
        sa.Column(
            "require_till",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("plant_units", "require_till")
