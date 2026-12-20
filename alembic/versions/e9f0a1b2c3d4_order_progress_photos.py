"""order progress photos for customer tracking timeline

Revision ID: e9f0a1b2c3d4
Revises: d7a2b9e4c1f3
Create Date: 2026-12-20 15:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "e9f0a1b2c3d4"
down_revision: Union[str, Sequence[str], None] = "d7a2b9e4c1f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "order_progress_photos",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "order_id",
            UUID(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stage", sa.String(40), nullable=False),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column("storage_key", sa.String(255), nullable=False),
        sa.Column(
            "uploaded_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_order_progress_photos_order_created",
        "order_progress_photos",
        ["order_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_order_progress_photos_order_created",
        table_name="order_progress_photos",
    )
    op.drop_table("order_progress_photos")
