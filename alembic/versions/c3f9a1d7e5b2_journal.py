"""Journal posts and photos; managers may write them

Revision ID: c3f9a1d7e5b2
Revises: b2e8d6f4a1c3
Create Date: 2026-12-05 10:00:00.000000
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c3f9a1d7e5b2"
down_revision: Union[str, Sequence[str], None] = "b2e8d6f4a1c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id():
    return sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        server_default=sa.text("gen_random_uuid()"),
    )


def _user(name):
    return sa.Column(
        name,
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
    )


def upgrade() -> None:
    op.create_table(
        "journal_posts",
        _id(),
        sa.Column("slug", sa.String(80), unique=True),
        sa.Column("live", postgresql.JSONB),
        sa.Column("draft", postgresql.JSONB),
        sa.Column("draft_state", sa.String(10)),
        sa.Column("review_note", sa.String(500)),
        _user("author_id"),
        sa.Column("version", sa.Integer, nullable=False, server_default=sa.text("1")),
        sa.Column("published_on", sa.Date),
        sa.Column("submitted_at", sa.DateTime),
        sa.Column("decided_at", sa.DateTime),
        _user("decided_by"),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )
    op.create_table(
        "journal_photos",
        _id(),
        sa.Column(
            "post_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("journal_posts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("storage_key", sa.String(300), nullable=False),
        sa.Column("storage", sa.String(10), nullable=False),
        sa.Column("alt", sa.String(200)),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_journal_photos_post_id", "journal_photos", ["post_id"])
    _grant()


def _grant() -> None:
    """Add the writing right to the manager's built-in policy (safe to run twice)."""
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
    if "site:journal:write" not in stmts[0]["actions"]:
        stmts[0]["actions"].append("site:journal:write")
        bind.execute(
            sa.text(
                "UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"
            ),
            {"d": json.dumps(doc), "i": row.id},
        )


def downgrade() -> None:
    op.drop_table("journal_photos")
    op.drop_table("journal_posts")
