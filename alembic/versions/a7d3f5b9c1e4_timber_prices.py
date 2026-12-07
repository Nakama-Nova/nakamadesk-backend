"""timber price list

Revision ID: a7d3f5b9c1e4
Revises: f6c2e4a8b0d3
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a7d3f5b9c1e4"
down_revision: Union[str, Sequence[str], None] = "f6c2e4a8b0d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _uuid(name, *args, **kw):
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kw)


def upgrade() -> None:
    op.create_table(
        "timber_prices",
        _uuid("id", primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _uuid("species_id", sa.ForeignKey("timber_species.id"), nullable=False),
        _uuid("grade_id", sa.ForeignKey("timber_grades.id"), nullable=True),
        sa.Column("form", sa.String(), nullable=False),
        sa.Column("unit", sa.String(), nullable=False),
        sa.Column("rate", sa.Numeric(12, 2), nullable=False),
        _uuid("updated_by", sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "species_id",
            "grade_id",
            "form",
            "unit",
            name="uq_timber_prices_what",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint("form IN ('log', 'sawn')", name="ck_timber_prices_form"),
        sa.CheckConstraint(
            "unit IN ('cft', 'rft', 'piece', 'kg')", name="ck_timber_prices_unit"
        ),
        sa.CheckConstraint("rate > 0", name="ck_timber_prices_rate"),
    )


def downgrade() -> None:
    op.drop_table("timber_prices")
