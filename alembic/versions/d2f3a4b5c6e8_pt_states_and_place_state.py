"""Professional tax for Andhra Pradesh and Tamil Nadu; the state a place is in

Revision ID: d2f3a4b5c6e8
Revises: c1e2f3a4b5d7
Create Date: 2026-12-02 15:00:00.000000

plant_units.state: where the place is. pt_slabs.period_months / collect_months: Tamil Nadu
takes professional tax half-yearly (August and January pay) on the half year's pay.

Seeded slabs, from the usual published tables. THEY MUST BE CONFIRMED by the accountant
(the states revise them): Andhra Pradesh monthly: nil to 15,000, 150 to 20,000, 200 above.
Tamil Nadu half-yearly, Greater Chennai Corporation's figures from the second half of 2024-25,
deducted from August and January pay: nil to 21,000, 180 to 30,000, 425 to 45,000, 930 to
60,000, 1,025 to 75,000, 1,250 above. Other local bodies in the state may differ.
Karnataka was seeded earlier.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "d2f3a4b5c6e8"
down_revision: Union[str, Sequence[str], None] = "c1e2f3a4b5d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SINCE = "2000-01-01"
# state, min, max, amount, period_months, collect_months
SLABS = [
    ("Andhra Pradesh", 0, 15000, 0, 1, ""),
    ("Andhra Pradesh", 15000.01, 20000, 150, 1, ""),
    ("Andhra Pradesh", 20000.01, None, 200, 1, ""),
    ("Tamil Nadu", 0, 21000, 0, 6, "8,1"),
    ("Tamil Nadu", 21000.01, 30000, 180, 6, "8,1"),
    ("Tamil Nadu", 30000.01, 45000, 425, 6, "8,1"),
    ("Tamil Nadu", 45000.01, 60000, 930, 6, "8,1"),
    ("Tamil Nadu", 60000.01, 75000, 1025, 6, "8,1"),
    ("Tamil Nadu", 75000.01, None, 1250, 6, "8,1"),
]


def upgrade() -> None:
    op.add_column("plant_units", sa.Column("state", sa.String(), nullable=True))
    op.add_column(
        "pt_slabs",
        sa.Column("period_months", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "pt_slabs",
        sa.Column("collect_months", sa.String(), nullable=False, server_default=""),
    )
    bind = op.get_bind()
    for state, lo, hi, amount, period, collect in SLABS:
        bind.execute(
            sa.text(
                "INSERT INTO pt_slabs (state, min_amount, max_amount, amount, period_months, collect_months, from_date) "
                "VALUES (:s, :lo, :hi, :a, :p, :c, :d)"
            ),
            {
                "s": state,
                "lo": lo,
                "hi": hi,
                "a": amount,
                "p": period,
                "c": collect,
                "d": SINCE,
            },
        )


def downgrade() -> None:
    op.execute("DELETE FROM pt_slabs WHERE state IN ('Andhra Pradesh', 'Tamil Nadu')")
    op.drop_column("pt_slabs", "collect_months")
    op.drop_column("pt_slabs", "period_months")
    op.drop_column("plant_units", "state")
