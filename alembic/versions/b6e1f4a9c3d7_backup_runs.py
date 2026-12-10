"""what the Drive backup did

Revision ID: b6e1f4a9c3d7
Revises: b5e1f3a8c2d7
"""

import sqlalchemy as sa

from alembic import op

revision = "b6e1f4a9c3d7"
down_revision = "b5e1f3a8c2d7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "backup_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True)),
        sa.Column("requested_by", sa.String(80)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("db_bytes", sa.BigInteger()),
        sa.Column("files_count", sa.Integer()),
    )
    # Supabase exposes the public schema through its REST API: keep this table closed to it.
    op.execute("ALTER TABLE backup_runs ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("backup_runs")
