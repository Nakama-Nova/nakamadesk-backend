"""demolition pictures; a building's short account and map point

Revision ID: f9e0a1b2c3d5
Revises: d8e0f1a2b3c4
Create Date: 2026-12-03 10:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "f9e0a1b2c3d5"
down_revision: Union[str, Sequence[str], None] = "d8e0f1a2b3c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("demo_buildings", sa.Column("about", sa.Text(), nullable=True))
    op.add_column(
        "demo_buildings", sa.Column("latitude", sa.Numeric(9, 6), nullable=True)
    )
    op.add_column(
        "demo_buildings", sa.Column("longitude", sa.Numeric(9, 6), nullable=True)
    )
    op.create_table(
        "demo_photos",
        sa.Column(
            "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "building_id", UUID, sa.ForeignKey("demo_buildings.id"), nullable=False
        ),
        sa.Column("stage", sa.String(), nullable=False),
        sa.Column("caption", sa.String(), nullable=True),
        sa.Column("storage_key", sa.String(), nullable=False),
        sa.Column("content_type", sa.String(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("taken_at", sa.DateTime(), nullable=True),
        sa.Column("place_from", sa.String(), nullable=True),
        sa.Column("latitude", sa.Numeric(9, 6), nullable=True),
        sa.Column("longitude", sa.Numeric(9, 6), nullable=True),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "stage IN ('before', 'during', 'after', 'item', 'paper')",
            name="ck_demo_photo_stage",
        ),
    )
    op.create_index("ix_demo_photos_building_id", "demo_photos", ["building_id"])


def downgrade() -> None:
    op.drop_table("demo_photos")
    for col in ("longitude", "latitude", "about"):
        op.drop_column("demo_buildings", col)
