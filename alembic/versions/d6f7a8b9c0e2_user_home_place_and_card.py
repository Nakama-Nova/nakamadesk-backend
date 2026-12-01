"""Staff home place and ID card code

Revision ID: d6f7a8b9c0e2
Revises: b4d5e6f7a8c0
Create Date: 2026-12-01 12:00:00.000000

users.plant_unit_id: where a person works (place-limited roles use it to see staff).
users.card_hash: sha256 of the code on the ID card QR.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d6f7a8b9c0e2"
down_revision: Union[str, Sequence[str], None] = "b4d5e6f7a8c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "plant_unit_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("plant_units.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_users_plant_unit_id", "users", ["plant_unit_id"])
    op.add_column("users", sa.Column("card_hash", sa.String(), nullable=True))
    op.create_unique_constraint("uq_users_card_hash", "users", ["card_hash"])


def downgrade() -> None:
    op.drop_constraint("uq_users_card_hash", "users", type_="unique")
    op.drop_column("users", "card_hash")
    op.drop_index("ix_users_plant_unit_id", table_name="users")
    op.drop_column("users", "plant_unit_id")
