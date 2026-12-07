"""Partners in a demolition building, the money they put in and take out, and its account

Revision ID: f6c2d4e8a0b3
Revises: e5b1c3d7f9a2
Create Date: 2026-12-07 18:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f6c2d4e8a0b3"
down_revision: Union[str, Sequence[str], None] = "e5b1c3d7f9a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _col(name, target=None, nullable=False, **kw):
    args = [sa.ForeignKey(target)] if target else []
    return sa.Column(
        name, postgresql.UUID(as_uuid=True), *args, nullable=nullable, **kw
    )


def _start():
    return (
        _col("id", primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _col("building_id", "demo_buildings.id"),
    )


def _end():
    return (
        _col("created_by", "users.id"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade() -> None:
    op.create_table(
        "demo_partners",
        *_start(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("share_percent", sa.Numeric(5, 2), nullable=False),
        *_end(),
        sa.CheckConstraint(
            "share_percent > 0 AND share_percent < 100", name="ck_demo_partner_share"
        ),
    )
    op.create_index("ix_demo_partners_building_id", "demo_partners", ["building_id"])
    op.create_table(
        "demo_partner_money",
        *_start(),
        _col("partner_id", "demo_partners.id"),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("direction", sa.String(), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("note", sa.String(), nullable=True),
        *_end(),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        _col("voided_by", "users.id", nullable=True),
        sa.Column("void_reason", sa.String(), nullable=True),
        sa.CheckConstraint("amount > 0", name="ck_demo_partner_amount"),
        sa.CheckConstraint(
            "direction IN ('in', 'out')", name="ck_demo_partner_direction"
        ),
    )
    for column in ("building_id", "partner_id"):
        op.create_index(
            f"ix_demo_partner_money_{column}", "demo_partner_money", [column]
        )
    op.execute(
        "INSERT INTO finance_accounts (code, name, type, normal_side, created_at) "
        "VALUES ('2500', 'Partners'' money', 'liability', 'credit', timezone('utc', now())) "
        "ON CONFLICT (code) DO NOTHING"
    )


def downgrade() -> None:
    # the ledger account stays: it may already hold entries, which are never deleted
    op.drop_table("demo_partner_money")
    op.drop_table("demo_partners")
