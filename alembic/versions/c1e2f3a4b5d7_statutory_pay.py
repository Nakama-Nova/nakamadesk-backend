"""Statutory pay: salary structures, dated rates, professional tax slabs, and their actions

Revision ID: c1e2f3a4b5d7
Revises: c2d3e4f5a6b7
Create Date: 2026-12-02 12:00:00.000000

Seeds the PF and ESI rates and the Karnataka professional tax slabs. They are the figures
usually quoted for these laws and MUST be confirmed by the accountant before pay is run from
them; a change is a new row with a new from_date (never an edit). statutory:payroll:read and
statutory:structure:write go to the manager (the owner has * already). Safe to run twice.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c1e2f3a4b5d7"
down_revision: Union[str, Sequence[str], None] = "c2d3e4f5a6b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ACTIONS = ["statutory:payroll:read", "statutory:structure:write"]
UUID = postgresql.UUID(as_uuid=True)
GEN = sa.text("gen_random_uuid()")
SINCE = "2000-01-01"
# S.O. 5109(E): the PF ceiling is 25,000 from 17 September 2026. A month is worked out with one
# ceiling, so it applies here from October; September 2026 itself (split mid-month) stays manual.
PF_CEILING_2026 = (
    25000,
    "2026-10-01",
    "PF wage ceiling raised (S.O. 5109(E), 17 Sep 2026)",
)

RATES = [
    ("pf", "employee_pct", 12, "Employee share of PF wage"),
    ("pf", "employer_total_pct", 12, "Employer share, split into pension (EPS) and PF"),
    ("pf", "eps_pct", 8.33, "Pension share, on the wage capped at the ceiling"),
    ("pf", "edli_pct", 0.5, "EDLI contribution, on the capped wage"),
    ("pf", "admin_pct", 0.5, "PF administration charge"),
    ("pf", "wage_ceiling", 15000, "Monthly PF wage ceiling"),
    ("esi", "employee_pct", 0.75, "Employee share of gross wages"),
    ("esi", "employer_pct", 3.25, "Employer share of gross wages"),
    ("esi", "wage_ceiling", 21000, "ESI applies up to this monthly gross"),
]
KARNATAKA = [(0, 24999.99, 0, None), (25000, None, 200, 300)]


def upgrade() -> None:
    op.create_table(
        "statutory_rates",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("law", sa.String(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("value", sa.Numeric(14, 4), nullable=False),
        sa.Column("from_date", sa.Date(), nullable=False),
        sa.Column("to_date", sa.Date(), nullable=True),
        sa.Column("note", sa.String(), nullable=True),
    )
    op.create_index(
        "ix_statutory_rates_lookup", "statutory_rates", ["law", "code", "from_date"]
    )
    op.create_table(
        "pt_slabs",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("min_amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("max_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("feb_amount", sa.Numeric(10, 2), nullable=True),
        sa.Column("from_date", sa.Date(), nullable=False),
        sa.Column("to_date", sa.Date(), nullable=True),
    )
    op.create_index("ix_pt_slabs_state", "pt_slabs", ["state"])
    op.create_table(
        "salary_structures",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("basic", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("da", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("hra", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column(
            "other_allowance", sa.Numeric(12, 2), nullable=False, server_default="0"
        ),
        sa.Column(
            "pf_applicable",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "pf_on_full_wage",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "esi_applicable",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("pt_state", sa.String(), nullable=True),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_salary_structures_user", "salary_structures", ["user_id", "effective_from"]
    )

    bind = op.get_bind()
    for law, code, value, note in RATES:
        bind.execute(
            sa.text(
                "INSERT INTO statutory_rates (law, code, value, from_date, note) VALUES (:l, :c, :v, :d, :n)"
            ),
            {"l": law, "c": code, "v": value, "d": SINCE, "n": note},
        )
    value, since, note = PF_CEILING_2026
    bind.execute(
        sa.text(
            "INSERT INTO statutory_rates (law, code, value, from_date, note) VALUES ('pf', 'wage_ceiling', :v, :d, :n)"
        ),
        {"v": value, "d": since, "n": note},
    )
    for lo, hi, amount, feb in KARNATAKA:
        bind.execute(
            sa.text(
                "INSERT INTO pt_slabs (state, min_amount, max_amount, amount, feb_amount, from_date) VALUES ('Karnataka', :lo, :hi, :a, :f, :d)"
            ),
            {"lo": lo, "hi": hi, "a": amount, "f": feb, "d": SINCE},
        )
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
    op.drop_table("salary_structures")
    op.drop_table("pt_slabs")
    op.drop_table("statutory_rates")
