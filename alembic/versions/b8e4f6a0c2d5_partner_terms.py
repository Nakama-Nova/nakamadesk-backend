"""How a demolition partner's money counts: fixed percentage, by money put in, or a debt

Revision ID: b8e4f6a0c2d5
Revises: f6c2d4e8a0b3
Create Date: 2026-12-07 22:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b8e4f6a0c2d5"
down_revision: Union[str, Sequence[str], None] = "f6c2d4e8a0b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "demo_partners",
        sa.Column("kind", sa.String(), nullable=False, server_default="percent"),
    )
    op.alter_column("demo_partners", "share_percent", nullable=True)
    op.drop_constraint("ck_demo_partner_share", "demo_partners")
    op.create_check_constraint(
        "ck_demo_partner_terms",
        "demo_partners",
        "(kind = 'percent' AND share_percent > 0 AND share_percent < 100) OR "
        "(kind IN ('invested', 'debt', 'ours') AND share_percent IS NULL)",
    )
    # 'ours' is the one row our own money is recorded against
    op.create_index(
        "uq_demo_partner_ours",
        "demo_partners",
        ["building_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'ours'"),
    )


def downgrade() -> None:
    # fails, rather than loses anything, once partners without a percentage exist
    op.drop_index("uq_demo_partner_ours", "demo_partners")
    op.drop_constraint("ck_demo_partner_terms", "demo_partners")
    op.alter_column("demo_partners", "share_percent", nullable=False)
    op.create_check_constraint(
        "ck_demo_partner_share",
        "demo_partners",
        "share_percent > 0 AND share_percent < 100",
    )
    op.drop_column("demo_partners", "kind")
