"""POS till sessions and cash movements, and their actions for the built-in roles

Revision ID: e7a8b9c0d1f3
Revises: c5e6f7a8b9d1
Create Date: 2026-12-01 18:00:00.000000

pos:till:open goes to manager and sales; pos:till:cash_move and pos:till:manage to the
manager only (the owner has * already). Safe to run twice.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e7a8b9c0d1f3"
down_revision: Union[str, Sequence[str], None] = "c5e6f7a8b9d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DESK = ["pos:till:open"]
BOSS = DESK + ["pos:till:cash_move", "pos:till:manage"]
GRANTS = {"manager": BOSS, "sales": DESK}

UUID = postgresql.UUID(as_uuid=True)
GEN = sa.text("gen_random_uuid()")


def upgrade() -> None:
    op.create_table(
        "till_sessions",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column(
            "plant_unit_id", UUID, sa.ForeignKey("plant_units.id"), nullable=False
        ),
        sa.Column("status", sa.String(), nullable=False, server_default="open"),
        sa.Column("opened_by", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "opening_float", sa.Numeric(12, 2), nullable=False, server_default="0"
        ),
        sa.Column("closed_by", UUID, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("counted_cash", sa.Numeric(12, 2), nullable=True),
        sa.Column("expected_cash", sa.Numeric(12, 2), nullable=True),
        sa.Column("variance", sa.Numeric(12, 2), nullable=True),
        sa.Column("count_breakdown", sa.JSON(), nullable=True),
        sa.Column("close_note", sa.String(), nullable=True),
        sa.Column("report", sa.JSON(), nullable=True),
        sa.CheckConstraint(
            "status IN ('open', 'closed')", name="ck_till_sessions_status"
        ),
    )
    op.create_index(
        "ix_till_sessions_place_opened", "till_sessions", ["plant_unit_id", "opened_at"]
    )
    op.create_index(
        "uq_till_sessions_one_open",
        "till_sessions",
        ["plant_unit_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_table(
        "till_cash_movements",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column(
            "session_id",
            UUID,
            sa.ForeignKey("till_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('pay_in', 'pay_out')", name="ck_till_cash_kind"),
        sa.CheckConstraint("amount > 0", name="ck_till_cash_amount"),
    )
    op.create_index(
        "ix_till_cash_movements_session_id", "till_cash_movements", ["session_id"]
    )

    bind = op.get_bind()
    for key, actions in GRANTS.items():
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
        have = stmts[0]["actions"]
        have += [a for a in actions if a not in have]
        bind.execute(
            sa.text(
                "UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"
            ),
            {"d": json.dumps(doc), "i": row.id},
        )


def downgrade() -> None:
    op.drop_table("till_cash_movements")
    op.drop_index("uq_till_sessions_one_open", table_name="till_sessions")
    op.drop_index("ix_till_sessions_place_opened", table_name="till_sessions")
    op.drop_table("till_sessions")
