"""the accountant / CA can look at the books, bills, expenses and pay

Revision ID: d9b4e1c7a3f5
Revises: c7a2d9e4f1b6
"""

import json

import sqlalchemy as sa

from alembic import op

revision = "d9b4e1c7a3f5"
down_revision = "c7a2d9e4f1b6"
branch_labels = None
depends_on = None

VIEW = (
    "reports:report:read",
    "reports:dashboard:read",
    "budgets:budget:read",
    "sales:sale:read",
    "sales:order:read",
    "sales:invoice:read",
    "sales:credit_note:read",
    "sales:customer:read",
    "sales:estimate:read",
    "purchases:purchase:read",
    "inventory:master:read",
    "items:item:read",
    "items:cost:read",
    "expenses:expense:read",
    "payroll:summary:read",
    "payroll:records:read_all",
    "statutory:payroll:read",
    "demolition:building:read",
    "labour:casual:read",
)


def _change(change_actions, label):
    bind = op.get_bind()
    row = bind.execute(
        sa.text(
            "SELECT id, document FROM iam_policies WHERE name = 'accountant-default'"
        )
    ).first()
    if row:
        doc = (
            row.document if isinstance(row.document, dict) else json.loads(row.document)
        )
        stmts = doc.setdefault("statements", [])
        if not stmts:
            stmts.append({"effect": "Allow", "actions": [], "resources": ["*"]})
        stmts[0]["actions"] = change_actions(stmts[0]["actions"])
        bind.execute(
            sa.text(
                "UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"
            ),
            {"d": json.dumps(doc), "i": row.id},
        )
    bind.execute(
        sa.text("UPDATE iam_roles SET label = :l WHERE key = 'accountant'"),
        {"l": label},
    )


def upgrade() -> None:
    _change(lambda have: have + [a for a in VIEW if a not in have], "Accountant / CA")


def downgrade() -> None:
    _change(lambda have: [a for a in have if a not in VIEW], "Accountant")
