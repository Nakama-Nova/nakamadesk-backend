"""SMS gateway settings saved by the owner

Revision ID: d1f7b3a9c5e2
Revises: c7a2d9e4f1b6
"""

import sqlalchemy as sa

from alembic import op

revision = "d1f7b3a9c5e2"
down_revision = "c7a2d9e4f1b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sms_gateway",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("api_url", sa.String(1000)),
        sa.Column("api_secret_enc", sa.String()),
        sa.Column("sender_id", sa.String(11)),
        sa.Column("entity_id", sa.String(30)),
        sa.Column("template_id", sa.String(30)),
        sa.Column("otp_template", sa.String(300)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_table("sms_gateway")
