"""staff joining details, notice acceptances, owner alert mail; weighbridge on demolition sales;
demolition is the owner's alone

Revision ID: d8e0f1a2b3c4
Revises: c7d8e0f1a2b3
Create Date: 2026-12-03 09:00:00.000000
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "d8e0f1a2b3c4"
down_revision: Union[str, Sequence[str], None] = "c7d8e0f1a2b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _stamp(name, nullable=False):
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=None if nullable else sa.text("now()"),
    )


def _user(name, **kw):
    return sa.Column(name, UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), **kw)


def _text(name, length=None):
    return sa.Column(name, sa.String(length), nullable=True)


def upgrade() -> None:
    op.create_table(
        "staff_details",
        _user("user_id", primary_key=True),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        _text("gender"),
        _text("father_or_spouse"),
        _text("marital_status"),
        _text("aadhaar_last4", 4),
        _text("pan", 10),
        _text("uan", 12),
        _text("esi_number", 17),
        _text("bank_account_number", 20),
        _text("ifsc", 11),
        _text("nominee_name"),
        _text("nominee_relation"),
        sa.Column("nominee_date_of_birth", sa.Date(), nullable=True),
        sa.Column("updated_by", UUID, sa.ForeignKey("users.id"), nullable=True),
        _stamp("updated_at"),
    )
    op.create_table(
        "notice_acceptances",
        _user("user_id", primary_key=True),
        sa.Column("version", sa.String(), primary_key=True),
        _stamp("accepted_at"),
    )
    op.create_table(
        "owner_mail",
        sa.Column(
            "id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("dedupe", sa.String(), nullable=True, unique=True),
        _stamp("created_at"),
        _stamp("sent_at", nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        _stamp("try_after", nullable=True),
        _text("last_error"),
    )
    op.create_index("ix_owner_mail_sent_at", "owner_mail", ["sent_at"])
    op.add_column("demo_recovered", _text("sale_basis"))
    op.add_column(
        "demo_recovered", sa.Column("weight_kg", sa.Numeric(12, 3), nullable=True)
    )
    op.add_column("demo_recovered", _text("weigh_slip"))

    # the owner records demolition work himself or herself
    bind = op.get_bind()
    row = bind.execute(
        sa.text("SELECT id, document FROM iam_policies WHERE name = 'manager-default'")
    ).first()
    if row:
        doc = (
            row.document if isinstance(row.document, dict) else json.loads(row.document)
        )
        for statement in doc.get("statements", []):
            statement["actions"] = [
                a
                for a in statement.get("actions", [])
                if not a.startswith("demolition:")
            ]
        bind.execute(
            sa.text(
                "UPDATE iam_policies SET document = CAST(:d AS jsonb) WHERE id = :i"
            ),
            {"d": json.dumps(doc), "i": row.id},
        )


def downgrade() -> None:
    for col in ("weigh_slip", "weight_kg", "sale_basis"):
        op.drop_column("demo_recovered", col)
    op.drop_table("owner_mail")
    op.drop_table("notice_acceptances")
    op.drop_table("staff_details")
