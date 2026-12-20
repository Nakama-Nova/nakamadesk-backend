"""Add production_machine_logs and order partner tracking columns.

Revision ID: a1b2c3d4e5f7
Revises: f7a1c9d3e5b8
Create Date: 2026-12-20
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "a1b2c3d4e5f7"
down_revision = ("f7a1c9d3e5b8", "9c8d7e6f5a4b")
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "production_machine_logs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("machine_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("hours", sa.Numeric(8, 2), nullable=False),
        sa.Column("bit_or_tool", sa.String(length=120), nullable=True),
        sa.Column(
            "bit_wear_cost",
            sa.Numeric(10, 2),
            server_default="0",
            nullable=False,
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("logged_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["production_jobs.id"]),
        sa.ForeignKeyConstraint(["machine_id"], ["machines.id"]),
        sa.ForeignKeyConstraint(["logged_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("hours > 0", name="ck_prod_machine_hours"),
        sa.CheckConstraint("bit_wear_cost >= 0", name="ck_prod_machine_bit_cost"),
    )
    op.create_index(
        "ix_production_machine_logs_job_id",
        "production_machine_logs",
        ["job_id"],
        unique=False,
    )
    op.create_index(
        "ix_production_machine_logs_machine_id",
        "production_machine_logs",
        ["machine_id"],
        unique=False,
    )
    op.add_column(
        "orders", sa.Column("partner_name", sa.String(length=120), nullable=True)
    )
    op.add_column(
        "orders",
        sa.Column("partner_commission_pct", sa.Numeric(5, 2), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("orders", "partner_commission_pct")
    op.drop_column("orders", "partner_name")
    op.drop_index(
        "ix_production_machine_logs_machine_id",
        table_name="production_machine_logs",
    )
    op.drop_index(
        "ix_production_machine_logs_job_id", table_name="production_machine_logs"
    )
    op.drop_table("production_machine_logs")
