"""Grant the cancel actions to the built-in manager

Revision ID: a1d9c7e5b3f2
Revises: e7c1a9d4b2f6
Create Date: 2026-12-03 18:00:00.000000

Data only, safe to run twice. The owner holds * already. Deleting unused designs,
restorations and demolition buildings is left to the owner.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "a1d9c7e5b3f2"
down_revision: Union[str, Sequence[str], None] = "e7c1a9d4b2f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GRANTS = {"manager": ["purchases:purchase:cancel", "production:job:cancel"]}


def upgrade() -> None:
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
    pass  # leaving extra actions on a role is harmless; nothing to undo
