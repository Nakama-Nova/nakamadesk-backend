"""estimates, GST on custom order pieces, and the rights for estimates

Revision ID: e2b7a9c4d6f8
Revises: d1a6f8c3e5b7

Only the manager is granted the new rights (the owner holds *). Safe to run on data:
existing order pieces get 0% GST, which is how they were billed before.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e2b7a9c4d6f8"
down_revision: Union[str, Sequence[str], None] = "d1a6f8c3e5b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RIGHTS = ["sales:estimate:read", "sales:estimate:write"]


def _uuid(name, *args, **kw):
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kw)


def _link(name, table):
    return _uuid(name, sa.ForeignKey(f"{table}.id", ondelete="SET NULL"))


def upgrade() -> None:
    op.create_table(
        "estimates",
        _uuid("id", primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("number", sa.String(), nullable=False, unique=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="open"),
        sa.Column("title", sa.String(), nullable=False),
        _link("customer_id", "customers"),
        sa.Column("party_name", sa.String(), nullable=False),
        sa.Column("party_phone", sa.String()),
        sa.Column("party_address", sa.String()),
        sa.Column("lines", postgresql.JSONB(), nullable=False),
        sa.Column("profit_percent", sa.Numeric(6, 2), nullable=False),
        sa.Column("gst_percent", sa.Numeric(5, 2), nullable=False),
        sa.Column("quoted_amount", sa.Numeric(12, 2)),
        sa.Column("direction", sa.String()),
        sa.Column("valid_days", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text()),
        _link("letter_id", "letters"),
        _link("order_id", "orders"),
        _link("building_id", "demo_buildings"),
        _uuid("created_by", sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('timber', 'furniture', 'carving', 'demolition')",
            name="ck_estimates_kind",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'accepted', 'rejected')", name="ck_estimates_status"
        ),
    )
    op.add_column(
        "order_items",
        sa.Column("gst_percent", sa.Numeric(5, 2), nullable=False, server_default="0"),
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
        have = stmts[0]["actions"]
        have += [a for a in RIGHTS if a not in have]
        bind.execute(
            sa.text(
                "UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"
            ),
            {"d": json.dumps(doc), "i": row.id},
        )


def downgrade() -> None:
    op.drop_column("order_items", "gst_percent")
    op.drop_table("estimates")
