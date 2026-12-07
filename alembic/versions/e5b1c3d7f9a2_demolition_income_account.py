"""The ledger account for demolition income (clearing fees, recovered goods sold)

Revision ID: e5b1c3d7f9a2
Revises: d4a0b2c6e8f1
Create Date: 2026-12-06 20:00:00.000000
"""

from typing import Sequence, Union

from alembic import op

revision: str = "e5b1c3d7f9a2"
down_revision: Union[str, Sequence[str], None] = "d4a0b2c6e8f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO finance_accounts (code, name, type, normal_side, created_at) "
        "VALUES ('4100', 'Demolition income', 'income', 'credit', timezone('utc', now())) "
        "ON CONFLICT (code) DO NOTHING"
    )


def downgrade() -> None:
    # the account stays: it may already hold entries, which are never deleted
    pass
