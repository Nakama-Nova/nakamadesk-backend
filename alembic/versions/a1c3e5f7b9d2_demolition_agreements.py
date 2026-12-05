"""demolition agreements and signature pictures

Revision ID: a1c3e5f7b9d2
Revises: c3f9a1d7e5b2
Create Date: 2026-12-05 12:00:00.000000

Also grants people:signature:write to the manager (the owner has * already).
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision: str = "a1c3e5f7b9d2"
down_revision: Union[str, Sequence[str], None] = "c3f9a1d7e5b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GRANT = "people:signature:write"


def _user(name, nullable=True):
    return sa.Column(name, UUID, sa.ForeignKey("users.id"), nullable=nullable)


def _time(name, **kw):
    return sa.Column(name, sa.DateTime(timezone=True), **kw)


def upgrade() -> None:
    op.create_table(
        "demo_agreements",
        sa.Column(
            "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "building_id", UUID, sa.ForeignKey("demo_buildings.id"), nullable=False
        ),
        sa.Column("number", sa.String(), nullable=False, unique=True),
        sa.Column("status", sa.String(), nullable=False, server_default="draft"),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        _user("prepared_by", nullable=False),
        _time("created_at", nullable=False, server_default=sa.text("now()")),
        _time("updated_at", nullable=False, server_default=sa.text("now()")),
        _user("submitted_by"),
        _time("submitted_at", nullable=True),
        sa.Column("preparer_signature_key", sa.String(), nullable=True),
        _user("approved_by"),
        _time("approved_at", nullable=True),
        sa.Column("approver_signature_key", sa.String(), nullable=True),
        sa.Column("payload", JSONB, nullable=True),
        sa.Column("return_note", sa.String(), nullable=True),
        _time("cancelled_at", nullable=True),
        sa.Column("cancel_reason", sa.String(), nullable=True),
        sa.Column("signed_on", sa.Date(), nullable=True),
        sa.Column("signed_files", JSONB, nullable=False, server_default="[]"),
        sa.CheckConstraint(
            "status IN ('draft', 'pending', 'approved', 'signed', 'cancelled')",
            name="ck_demo_agreement_status",
        ),
    )
    op.create_index(
        "ix_demo_agreements_building_id", "demo_agreements", ["building_id"]
    )
    op.create_table(
        "user_signatures",
        sa.Column(
            "user_id",
            UUID,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("storage_key", sa.String(), nullable=False),
        _time("uploaded_at", nullable=False, server_default=sa.text("now()")),
    )
    bind = op.get_bind()
    row = bind.execute(
        sa.text("SELECT id, document FROM iam_policies WHERE name = 'manager-default'")
    ).first()
    if row:
        doc = (
            row.document if isinstance(row.document, dict) else json.loads(row.document)
        )
        stmts = doc.setdefault("statements", [])
        if not stmts:
            stmts.append({"effect": "Allow", "actions": [], "resources": ["*"]})
        if GRANT not in stmts[0]["actions"]:
            stmts[0]["actions"].append(GRANT)
        bind.execute(
            sa.text(
                "UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"
            ),
            {"d": json.dumps(doc), "i": row.id},
        )


def downgrade() -> None:
    op.drop_table("user_signatures")
    op.drop_table("demo_agreements")
