"""e-way bill details on a bill

Revision ID: b8d4a6c0e2f5
Revises: a7d3f5b9c1e4
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b8d4a6c0e2f5"
down_revision: Union[str, Sequence[str], None] = "a7d3f5b9c1e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = (
    ("eway_bill_no", sa.String()),
    ("eway_vehicle_no", sa.String()),
    ("eway_distance_km", sa.Integer()),
    ("eway_to_state", sa.String()),
)


def upgrade() -> None:
    for name, kind in COLUMNS:
        op.add_column("sales", sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    for name, _kind in COLUMNS:
        op.drop_column("sales", name)
