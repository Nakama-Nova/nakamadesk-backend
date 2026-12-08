"""timber issued to a production job, and given back from it

Revision ID: e2b7a9d4f6c1
Revises: d1a6f8c3e5b7
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e2b7a9d4f6c1"
down_revision: Union[str, Sequence[str], None] = "d1a6f8c3e5b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = (
    "kind IN ('receive', 'move', 'issue', 'adjust', 'write_off', 'seasoning', "
    "'sale', 'sale_return')"
)
NEW = OLD[:-1] + ", 'job_return')"


def _kinds(rule: str) -> None:
    op.drop_constraint("ck_timber_movements_kind", "timber_movements", type_="check")
    op.create_check_constraint("ck_timber_movements_kind", "timber_movements", rule)


def upgrade() -> None:
    op.add_column(
        "timber_movements",
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("production_jobs.id"),
        ),
    )
    op.create_index("ix_timber_movements_job_id", "timber_movements", ["job_id"])
    _kinds(NEW)


def downgrade() -> None:
    op.execute("DELETE FROM timber_movements WHERE kind = 'job_return'")
    _kinds(OLD)
    op.drop_index("ix_timber_movements_job_id", "timber_movements")
    op.drop_column("timber_movements", "job_id")
