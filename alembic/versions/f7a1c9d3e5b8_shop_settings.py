"""Settings filled in from the apps, and who may write quotation terms

Revision ID: f7a1c9d3e5b8
Revises: e4a8c2f6b1d9
"""

import json

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "f7a1c9d3e5b8"
down_revision = "e4a8c2f6b1d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shop_settings",
        sa.Column("key", sa.String(40), primary_key=True),
        sa.Column("values", postgresql.JSONB(), nullable=False),
        sa.Column(
            "updated_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id")
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    bind = op.get_bind()
    row = bind.execute(
        sa.text("SELECT id, document FROM iam_policies WHERE name = 'manager-default'")
    ).first()
    if not row:
        return
    doc = row.document if isinstance(row.document, dict) else json.loads(row.document)
    stmts = doc.setdefault("statements", [])
    if not stmts:
        stmts.append({"effect": "Allow", "actions": [], "resources": ["*"]})
    if "letters:terms:write" not in stmts[0]["actions"]:
        stmts[0]["actions"].append("letters:terms:write")
    bind.execute(
        sa.text("UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"),
        {"d": json.dumps(doc), "i": row.id},
    )


def downgrade() -> None:
    op.drop_table("shop_settings")
