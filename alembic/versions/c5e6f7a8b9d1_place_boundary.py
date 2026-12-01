"""Place boundary drawn on the map

Revision ID: c5e6f7a8b9d1
Revises: b4d5e6f7a8c0
Create Date: 2026-12-01 16:00:00.000000

plant_units.boundary: a GeoJSON Polygon. Empty keeps the circle (latitude, longitude, radius_m).
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "c5e6f7a8b9d1"
down_revision: Union[str, Sequence[str], None] = "b4d5e6f7a8c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("plant_units", sa.Column("boundary", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("plant_units", "boundary")
