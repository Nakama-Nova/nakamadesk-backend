"""Site incidents: the accident register

Revision ID: d7a2b9e4c1f3
Revises: c6e2a8f4d1b7
Create Date: 2026-12-20 12:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d7a2b9e4c1f3"
down_revision: Union[str, Sequence[str], None] = "c6e2a8f4d1b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id(name="id", **kw):
    return sa.Column(name, postgresql.UUID(as_uuid=True), **kw)


def upgrade() -> None:
    op.create_table(
        "site_incidents",
        _id(primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("number", sa.String, nullable=False),
        sa.Column("occurred_on", sa.Date, nullable=False),
        sa.Column("occurred_time", sa.String),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("severity", sa.String, nullable=False),
        _id("place_id"),
        _id("building_id"),
        sa.Column("person_name", sa.String),
        sa.Column("person_role", sa.String),
        _id("user_id"),
        _id("casual_worker_id"),
        sa.Column("what_happened", sa.Text, nullable=False),
        sa.Column("injury", sa.Text),
        sa.Column("treatment", sa.Text),
        sa.Column("days_lost", sa.Integer, nullable=False, server_default="0"),
        sa.Column("reported_to", sa.String),
        sa.Column("corrective_action", sa.Text),
        sa.Column("status", sa.String, nullable=False, server_default="open"),
        sa.Column("closed_on", sa.Date),
        _id("recorded_by"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["place_id"], ["plant_units.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["building_id"], ["demo_buildings.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["casual_worker_id"], ["casual_workers.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["recorded_by"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_site_incidents_number", "site_incidents", ["number"], unique=True)
    op.create_index("ix_site_incidents_occurred_on", "site_incidents", ["occurred_on"])


def downgrade() -> None:
    op.drop_table("site_incidents")
