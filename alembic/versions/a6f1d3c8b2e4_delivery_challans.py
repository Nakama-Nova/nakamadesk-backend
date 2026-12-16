"""Delivery challans

Revision ID: a6f1d3c8b2e4
Revises: b5d1f7a3c9e2
Create Date: 2026-12-14 20:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a6f1d3c8b2e4"
down_revision: Union[str, Sequence[str], None] = "b5d1f7a3c9e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id(name="id", **kw):
    return sa.Column(name, postgresql.UUID(as_uuid=True), **kw)


def upgrade() -> None:
    op.create_table(
        "delivery_challans",
        _id(primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("number", sa.String, nullable=False),
        sa.Column("issued_on", sa.Date, nullable=False),
        sa.Column("reason", sa.String, nullable=False),
        sa.Column("party_name", sa.String, nullable=False),
        sa.Column("party_phone", sa.String),
        sa.Column("party_address", sa.Text),
        sa.Column("party_gstin", sa.String),
        sa.Column("vehicle_no", sa.String),
        sa.Column("driver_name", sa.String),
        sa.Column("notes", sa.Text),
        sa.Column("lines", postgresql.JSONB, nullable=False),
        sa.Column("letterhead", postgresql.JSONB, nullable=False),
        _id("sale_id"),
        _id("created_by"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.Column("cancel_reason", sa.String),
        sa.ForeignKeyConstraint(["sale_id"], ["sales.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_delivery_challans_number", "delivery_challans", ["number"], unique=True
    )
    op.create_index(
        "ix_delivery_challans_issued_on", "delivery_challans", ["issued_on"]
    )


def downgrade() -> None:
    op.drop_table("delivery_challans")
