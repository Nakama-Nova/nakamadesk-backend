"""Timber depot: species, grades, lots and their movement ledger, and the actions

Revision ID: b0d1e2f3a4c6
Revises: a9c0d1e2f3b5
Create Date: 2026-12-02 10:00:00.000000

timber:lot:read goes to manager and achari; receive, move, issue and master:write to the
manager only (the owner has * already). Safe to run twice.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b0d1e2f3a4c6"
down_revision: Union[str, Sequence[str], None] = "a9c0d1e2f3b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

VIEW = ["timber:lot:read"]
BOSS = VIEW + [
    "timber:lot:receive",
    "timber:lot:move",
    "timber:lot:issue",
    "timber:master:write",
]
GRANTS = {"manager": BOSS, "achari": VIEW}

UUID = postgresql.UUID(as_uuid=True)
GEN = sa.text("gen_random_uuid()")
NOW = sa.text("now()")


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS timber_lot_seq")
    op.create_table(
        "timber_species",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("local_name", sa.String(), nullable=True),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
    )
    op.create_table(
        "timber_grades",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
    )
    op.create_table(
        "timber_lots",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("lot_code", sa.String(), nullable=False),
        sa.Column(
            "species_id", UUID, sa.ForeignKey("timber_species.id"), nullable=False
        ),
        sa.Column("grade_id", UUID, sa.ForeignKey("timber_grades.id"), nullable=True),
        sa.Column("form", sa.String(), nullable=False),
        sa.Column("length_ft", sa.Numeric(8, 2), nullable=False),
        sa.Column("width_in", sa.Numeric(8, 2), nullable=True),
        sa.Column("thickness_in", sa.Numeric(8, 2), nullable=True),
        sa.Column("girth_in", sa.Numeric(8, 2), nullable=True),
        sa.Column("received_pieces", sa.Integer(), nullable=False),
        sa.Column("pieces", sa.Integer(), nullable=False),
        sa.Column("received_cft", sa.Numeric(12, 3), nullable=False),
        sa.Column("cft", sa.Numeric(12, 3), nullable=False),
        sa.Column("place_id", UUID, sa.ForeignKey("plant_units.id"), nullable=False),
        sa.Column("bay", sa.String(), nullable=True),
        sa.Column("seasoning", sa.String(), nullable=False, server_default="green"),
        sa.Column("seasoning_changed_on", sa.Date(), nullable=True),
        sa.Column("supplier_id", UUID, sa.ForeignKey("suppliers.id"), nullable=True),
        sa.Column("permit_no", sa.String(), nullable=True),
        sa.Column("permit_expiry", sa.Date(), nullable=True),
        sa.Column("cost_total", sa.Numeric(14, 2), nullable=True),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="in_stock"),
        sa.Column("notes", sa.String(), nullable=True),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW
        ),
        sa.CheckConstraint("form IN ('log', 'sawn')", name="ck_timber_lots_form"),
        sa.CheckConstraint(
            "seasoning IN ('green', 'air_dried', 'kiln_dried')",
            name="ck_timber_lots_seasoning",
        ),
        sa.CheckConstraint(
            "status IN ('in_stock', 'used_up', 'written_off')",
            name="ck_timber_lots_status",
        ),
        sa.CheckConstraint("pieces >= 0", name="ck_timber_lots_pieces"),
    )
    op.create_index("ix_timber_lots_lot_code", "timber_lots", ["lot_code"], unique=True)
    op.create_index(
        "ix_timber_lots_place_status", "timber_lots", ["place_id", "status"]
    )
    op.create_table(
        "timber_movements",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("lot_id", UUID, sa.ForeignKey("timber_lots.id"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("pieces_delta", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cft_delta", sa.Numeric(12, 3), nullable=False, server_default="0"),
        sa.Column(
            "from_place_id", UUID, sa.ForeignKey("plant_units.id"), nullable=True
        ),
        sa.Column("to_place_id", UUID, sa.ForeignKey("plant_units.id"), nullable=True),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW
        ),
        sa.CheckConstraint(
            "kind IN ('receive', 'move', 'issue', 'adjust', 'write_off', 'seasoning')",
            name="ck_timber_movements_kind",
        ),
    )
    op.create_index("ix_timber_movements_lot_id", "timber_movements", ["lot_id"])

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
    op.drop_table("timber_movements")
    op.drop_table("timber_lots")
    op.drop_table("timber_grades")
    op.drop_table("timber_species")
    op.execute("DROP SEQUENCE IF EXISTS timber_lot_seq")
