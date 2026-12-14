import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


def _id():
    return Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def _user(**kw):
    return Column(UUID(as_uuid=True), ForeignKey("users.id"), **kw)


def _created():
    return Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
    )


class Loan(Base):
    """Money borrowed: from a relative or friend, against gold, from a bank or a
    financier. It is owed back: neither income when it arrives nor a cost when it is
    repaid. Never deleted, only voided."""

    __tablename__ = "loans"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_loan_amount"),
        CheckConstraint(
            "source IN ('relative', 'friend', 'gold', 'bank', 'finance', 'other')",
            name="ck_loan_source",
        ),
        CheckConstraint(
            "interest_type IN ('none', 'simple', 'compound')", name="ck_loan_interest"
        ),
        CheckConstraint(
            "rate_basis IN ('per_100_month', 'percent_year')", name="ck_loan_basis"
        ),
        CheckConstraint("rate >= 0 AND compound_every > 0", name="ck_loan_rate"),
    )

    id = _id()
    lender_name = Column(String, nullable=False)
    taken_on = Column(Date, nullable=False, index=True)
    amount = Column(Numeric(12, 2), nullable=False)
    method = Column(String, nullable=False, default="cash", server_default="cash")
    source = Column(
        String, nullable=False, default="relative", server_default="relative"
    )
    # the terms: see app/services/loan_interest.py for how they are counted
    interest_type = Column(
        String, nullable=False, default="none", server_default="none"
    )
    rate = Column(Numeric(8, 3), nullable=False, default=0, server_default="0")
    rate_basis = Column(
        String, nullable=False, default="per_100_month", server_default="per_100_month"
    )
    compound_every = Column(Integer, nullable=False, default=12, server_default="12")
    months = Column(Integer, nullable=True)  # how long it is expected to be held
    gold_grams = Column(Numeric(10, 3), nullable=True)  # pledged, for a gold loan
    reference = Column(String, nullable=True)  # pledge receipt, loan account number
    note = Column(String, nullable=True)
    created_by = _user(nullable=False)
    created_at = _created()
    voided_at = Column(DateTime(timezone=True), nullable=True)
    voided_by = _user(nullable=True)
    void_reason = Column(String, nullable=True)


class LoanRepayment(Base):
    """Money given back: part of what was borrowed, interest, or both. The interest is
    a cost, so it is also an expense."""

    __tablename__ = "loan_repayments"
    __table_args__ = (
        CheckConstraint(
            "principal >= 0 AND interest >= 0 AND principal + interest > 0",
            name="ck_loan_repayment_amounts",
        ),
    )

    id = _id()
    loan_id = Column(
        UUID(as_uuid=True), ForeignKey("loans.id"), nullable=False, index=True
    )
    paid_on = Column(Date, nullable=False, index=True)
    principal = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    interest = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    method = Column(String, nullable=False, default="cash", server_default="cash")
    expense_id = Column(UUID(as_uuid=True), ForeignKey("expenses.id"), nullable=True)
    note = Column(String, nullable=True)
    created_by = _user(nullable=False)
    created_at = _created()
    voided_at = Column(DateTime(timezone=True), nullable=True)
    voided_by = _user(nullable=True)
    void_reason = Column(String, nullable=True)


class LoanUse(Base):
    """Where borrowed money went. A note on the loan only: nothing is posted to the
    ledger or written as an expense, because what was bought with the money is already
    recorded as a purchase or an expense."""

    __tablename__ = "loan_uses"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_loan_use_amount"),
        CheckConstraint(
            "area IN ('demolition', 'timber', 'carving', 'furniture', 'other')",
            name="ck_loan_use_area",
        ),
    )

    id = _id()
    loan_id = Column(
        UUID(as_uuid=True), ForeignKey("loans.id"), nullable=False, index=True
    )
    used_on = Column(Date, nullable=False)
    area = Column(String, nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    note = Column(String, nullable=True)
    created_by = _user(nullable=False)
    created_at = _created()
    voided_at = Column(DateTime(timezone=True), nullable=True)
    voided_by = _user(nullable=True)
    void_reason = Column(String, nullable=True)
