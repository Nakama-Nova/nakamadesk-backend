"""Add whatsapp_gateway and whatsapp_sessions tables

Revision ID: b2c3d4e5f6a8
Revises: a1b2c3d4e5f7
Create Date: 2026-12-21
"""

import sqlalchemy as sa

from alembic import op

revision = "b2c3d4e5f6a8"
down_revision = "a1b2c3d4e5f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_gateway",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("phone_number_id", sa.String(length=64), nullable=True),
        sa.Column("verify_token", sa.String(length=128), nullable=True),
        sa.Column("access_token_enc", sa.String(), nullable=True),
        sa.Column("app_secret_enc", sa.String(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "whatsapp_sessions",
        sa.Column("phone", sa.String(length=20), primary_key=True),
        sa.Column("state", sa.String(length=40), nullable=False, server_default="MENU"),
        sa.Column("context_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("whatsapp_sessions")
    op.drop_table("whatsapp_gateway")
