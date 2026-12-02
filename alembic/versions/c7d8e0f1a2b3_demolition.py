"""demolition contracts: buildings, instalments, payments, costs, what came out; coolie days
can belong to a building

Revision ID: c7d8e0f1a2b3
Revises: b6c7d8e0f1a2
Create Date: 2026-12-02 23:45:00.000000

The demolition:* actions go to the manager (the owner has * already). Safe to run twice.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "c7d8e0f1a2b3"
down_revision: Union[str, Sequence[str], None] = "b6c7d8e0f1a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ACTIONS = [
    "demolition:building:read",
    "demolition:building:write",
    "demolition:money:write",
]


def _id():
    return sa.Column(
        "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
    )


def _ref(name, target, nullable=False):
    return sa.Column(name, UUID, sa.ForeignKey(target), nullable=nullable)


def _text(name, nullable=True):
    return sa.Column(name, sa.String(), nullable=nullable)


def _money(name, nullable=False):
    return sa.Column(name, sa.Numeric(14, 2), nullable=nullable)


def _day(name, nullable=True):
    return sa.Column(name, sa.Date(), nullable=nullable)


def _made():
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def _voidable():
    return (
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        _ref("voided_by", "users.id", nullable=True),
        _text("void_reason"),
    )


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS demo_building_seq")
    op.create_table(
        "demo_buildings",
        _id(),
        sa.Column("code", sa.String(), nullable=False, unique=True),
        _text("name", False),
        _text("client_kind", False),
        _text("client_name"),
        _text("contact"),
        _text("address"),
        _text("order_no"),
        _day("agreement_date"),
        _day("deadline"),
        _text("direction", False),
        _money("agreed_amount"),
        sa.Column("status", sa.String(), nullable=False, server_default="won"),
        _ref("place_id", "plant_units.id"),
        _text("tax_note"),
        _text("notes"),
        _ref("created_by", "users.id"),
        _made(),
        sa.CheckConstraint(
            "client_kind IN ('government', 'private')", name="ck_demo_kind"
        ),
        sa.CheckConstraint(
            "direction IN ('we_pay', 'they_pay')", name="ck_demo_direction"
        ),
        sa.CheckConstraint(
            "status IN ('quoting', 'won', 'working', 'cleared', 'closed')",
            name="ck_demo_status",
        ),
    )
    op.create_index("ix_demo_buildings_place_id", "demo_buildings", ["place_id"])
    op.create_table(
        "demo_dues",
        _id(),
        _ref("building_id", "demo_buildings.id"),
        _day("due_date", False),
        _money("amount"),
        _text("note"),
        sa.CheckConstraint("amount > 0", name="ck_demo_due_amount"),
    )
    op.create_table(
        "demo_payments",
        _id(),
        _ref("building_id", "demo_buildings.id"),
        _day("paid_on", False),
        _money("amount"),
        _text("purpose", False),
        _text("method", False),
        _text("reference"),
        _ref("expense_id", "expenses.id", nullable=True),
        _ref("created_by", "users.id"),
        _made(),
        *_voidable(),
        sa.CheckConstraint("amount > 0", name="ck_demo_pay_amount"),
        sa.CheckConstraint(
            "purpose IN ('price', 'deposit', 'deposit_refund')", name="ck_demo_purpose"
        ),
    )
    op.create_table(
        "demo_costs",
        _id(),
        _ref("building_id", "demo_buildings.id"),
        _day("spent_on", False),
        _text("kind", False),
        _money("amount"),
        _text("payee"),
        _text("method", False),
        _text("vehicle_no"),
        sa.Column("trips", sa.Integer(), nullable=True),
        _text("note"),
        _ref("expense_id", "expenses.id"),
        _ref("created_by", "users.id"),
        _made(),
        *_voidable(),
        sa.CheckConstraint("amount > 0", name="ck_demo_cost_amount"),
        sa.CheckConstraint(
            "kind IN ('load', 'machine', 'permit', 'fuel', 'food', 'other')",
            name="ck_demo_cost_kind",
        ),
    )
    op.create_table(
        "demo_recovered",
        _id(),
        _ref("building_id", "demo_buildings.id"),
        _text("kind", False),
        _text("wood"),
        _text("description"),
        sa.Column("quantity", sa.Numeric(12, 3), nullable=False),
        _text("unit", False),
        _money("estimated_value"),
        sa.Column("state", sa.String(), nullable=False, server_default="at_site"),
        _day("sold_on"),
        _money("sold_amount", True),
        _money("sold_tax", True),
        _text("buyer"),
        _text("sale_reference"),
        _ref("created_by", "users.id"),
        _made(),
        sa.CheckConstraint("quantity > 0", name="ck_demo_rec_quantity"),
        sa.CheckConstraint(
            "state IN ('at_site', 'in_yard', 'sold', 'used', 'written_off')",
            name="ck_demo_rec_state",
        ),
    )
    for table in ("demo_dues", "demo_payments", "demo_costs", "demo_recovered"):
        op.create_index(f"ix_{table}_building_id", table, ["building_id"])
    op.add_column(
        "casual_days", _ref("building_id", "demo_buildings.id", nullable=True)
    )
    op.create_index("ix_casual_days_building_id", "casual_days", ["building_id"])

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
        have = stmts[0]["actions"]
        have += [a for a in ACTIONS if a not in have]
        bind.execute(
            sa.text(
                "UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"
            ),
            {"d": json.dumps(doc), "i": row.id},
        )


def downgrade() -> None:
    op.drop_index("ix_casual_days_building_id", table_name="casual_days")
    op.drop_column("casual_days", "building_id")
    for table in ("demo_recovered", "demo_costs", "demo_payments", "demo_dues"):
        op.drop_table(table)
    op.drop_table("demo_buildings")
    op.execute("DROP SEQUENCE IF EXISTS demo_building_seq")
