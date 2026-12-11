"""two-step sign-in with an authenticator app

Revision ID: e4a8c2f6b1d9
Revises: c7a2e9d4f1b8
"""

import sqlalchemy as sa

from alembic import op

revision = "e4a8c2f6b1d9"
down_revision = "c7a2e9d4f1b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("totp_secret", sa.String(), nullable=True))
    op.add_column(
        "users", sa.Column("totp_enabled_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("users", sa.Column("totp_last_step", sa.BigInteger(), nullable=True))
    op.add_column("users", sa.Column("totp_recovery", sa.String(), nullable=True))


def downgrade() -> None:
    for column in ("totp_recovery", "totp_last_step", "totp_enabled_at", "totp_secret"):
        op.drop_column("users", column)
