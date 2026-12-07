import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


def _today():
    from app.services.profit_service import india_today  # it imports the models

    return india_today()


def _id():
    return Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


class StatutoryRate(Base):
    """
    A statutory rate or ceiling, with the dates it applies for: law ("pf", "esi"), code
    ("employee_pct", "wage_ceiling"...), value. A change in the law is a new row with a new
    from_date, never an edit, so an old month always recomputes with the rate it used.
    """

    __tablename__ = "statutory_rates"
    __table_args__ = (Index("ix_statutory_rates_lookup", "law", "code", "from_date"),)
    id = _id()
    law = Column(String, nullable=False)
    code = Column(String, nullable=False)
    value = Column(Numeric(14, 4), nullable=False)
    from_date = Column(Date, nullable=False)
    to_date = Column(Date, nullable=True)
    note = Column(String, nullable=True)


class PtSlab(Base):
    """Professional tax: one slab for a state. amount is per month; feb_amount, when set,
    replaces it in February (Karnataka collects the year's remainder then)."""

    __tablename__ = "pt_slabs"
    id = _id()
    state = Column(String, nullable=False, index=True)
    min_amount = Column(Numeric(12, 2), nullable=False)  # monthly gross from
    max_amount = Column(
        Numeric(12, 2), nullable=True
    )  # to and including; empty = no top
    amount = Column(Numeric(10, 2), nullable=False)
    # 1 = taken every month. 6 = half-yearly (Tamil Nadu): the slab is on the half-year's pay
    # and the tax is taken only in the months listed in collect_months ("3,9").
    period_months = Column(Integer, nullable=False, default=1, server_default="1")
    collect_months = Column(String, nullable=False, default="", server_default="")
    feb_amount = Column(Numeric(10, 2), nullable=True)
    from_date = Column(Date, nullable=False)
    to_date = Column(Date, nullable=True)


class SalaryStructure(Base):
    """
    What a person earns each month, split the way the law reads it: basic and dearness
    allowance are the PF wage, the rest is not. A new row from a new date replaces the old
    one for the months after it; earlier months keep theirs.
    """

    __tablename__ = "salary_structures"
    __table_args__ = (Index("ix_salary_structures_user", "user_id", "effective_from"),)
    id = _id()
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    effective_from = Column(Date, nullable=False, default=_today)
    basic = Column(Numeric(12, 2), nullable=False, default=0)
    da = Column(Numeric(12, 2), nullable=False, default=0)
    hra = Column(Numeric(12, 2), nullable=False, default=0)
    other_allowance = Column(Numeric(12, 2), nullable=False, default=0)
    pf_applicable = Column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    pf_on_full_wage = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    esi_applicable = Column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    pt_state = Column(
        String, nullable=True
    )  # which state's professional tax; empty = none
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
