"""Task board: tasks and their history; the staff roles may use it

Revision ID: d8f2b6a4c9e1
Revises: b8e4f6a0c2d5
Create Date: 2026-12-05 12:00:00.000000
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d8f2b6a4c9e1"
down_revision: Union[str, Sequence[str], None] = "b8e4f6a0c2d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ACTION = "tasks:task:work"
ROLES = ["manager", "sales", "achari", "worker", "artisan"]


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
    op.execute("CREATE SEQUENCE task_number_seq")
    op.create_table(
        "tasks",
        _id(),
        sa.Column(
            "number",
            sa.Integer,
            nullable=False,
            unique=True,
            server_default=sa.text("nextval('task_number_seq')"),
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("priority", sa.String(10), nullable=False),
        _user("assignee_id"),
        _user("created_by"),
        sa.Column("due_date", sa.Date),
        sa.Column("blocked_reason", sa.String(500)),
        sa.Column("completed_at", sa.DateTime),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_tasks_assignee_id", "tasks", ["assignee_id"])
    op.create_index("ix_tasks_created_by", "tasks", ["created_by"])
    op.create_table(
        "task_events",
        _id(),
        sa.Column(
            "task_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        _user("actor_id"),
        sa.Column("kind", sa.String(10), nullable=False),
        _user("to_user_id"),
        sa.Column("from_status", sa.String(20)),
        sa.Column("to_status", sa.String(20)),
        sa.Column("note", sa.String(2000)),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_task_events_task_id", "task_events", ["task_id"])
    op.create_index("ix_task_events_created_at", "task_events", ["created_at"])
    _grant()


def _grant() -> None:
    """Add the board to the built-in staff policies (safe to run twice)."""
    bind = op.get_bind()
    for key in ROLES:
        row = bind.execute(
            sa.text("SELECT id, document FROM iam_policies WHERE name = :n"),
            {"n": f"{key}-default"},
        ).first()
        if not row:
            continue
        doc = (
            row.document if isinstance(row.document, dict) else json.loads(row.document)
        )
        stmts = doc.setdefault("statements", [])
        if not stmts:
            stmts.append({"effect": "Allow", "actions": [], "resources": ["*"]})
        if ACTION not in stmts[0]["actions"]:
            stmts[0]["actions"].append(ACTION)
            bind.execute(
                sa.text(
                    "UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"
                ),
                {"d": json.dumps(doc), "i": row.id},
            )


def downgrade() -> None:
    op.drop_table("task_events")
    op.drop_table("tasks")
    op.execute("DROP SEQUENCE task_number_seq")
