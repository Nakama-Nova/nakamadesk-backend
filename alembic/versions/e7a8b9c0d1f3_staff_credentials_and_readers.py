"""Staff credentials (QR and RFID), access readers and the scan log

Revision ID: e7a8b9c0d1f3
Revises: c5e6f7a8b9d1
Create Date: 2026-12-01 18:00:00.000000

The ID card QR code moves from users.card_hash into staff_credentials (kind "qr"); the old
column is left in place, unused, and can be dropped later.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e7a8b9c0d1f3"
down_revision: Union[str, Sequence[str], None] = "c5e6f7a8b9d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "staff_credentials",
        sa.Column(
            "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "user_id",
            UUID,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("hash", sa.String(), nullable=False),
        sa.Column("label", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("kind", "hash", name="uq_staff_credentials_kind_hash"),
        sa.CheckConstraint("kind IN ('qr', 'rfid')", name="ck_staff_credentials_kind"),
    )
    op.create_index("ix_staff_credentials_user_id", "staff_credentials", ["user_id"])
    op.execute(
        "INSERT INTO staff_credentials (user_id, kind, hash, label, created_at) "
        "SELECT id, 'qr', card_hash, 'card', now() FROM users WHERE card_hash IS NOT NULL"
    )

    op.create_table(
        "access_readers",
        sa.Column(
            "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column(
            "plant_unit_id", UUID, sa.ForeignKey("plant_units.id"), nullable=False
        ),
        sa.Column("token_hash", sa.String(), nullable=False, unique=True),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_access_readers_plant_unit_id", "access_readers", ["plant_unit_id"]
    )

    op.create_table(
        "access_events",
        sa.Column(
            "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "reader_id", UUID, sa.ForeignKey("access_readers.id"), nullable=False
        ),
        sa.Column(
            "user_id",
            UUID,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "credential_id", UUID, sa.ForeignKey("staff_credentials.id"), nullable=True
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("result", sa.String(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_access_events_reader_id", "access_events", ["reader_id"])
    op.create_index("ix_access_events_result", "access_events", ["result"])
    op.create_index("ix_access_events_at", "access_events", ["at"])


def downgrade() -> None:
    op.drop_table("access_events")
    op.drop_table("access_readers")
    op.drop_table("staff_credentials")
