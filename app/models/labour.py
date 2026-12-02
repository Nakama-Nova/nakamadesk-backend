import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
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


def _now():
    return datetime.now(timezone.utc)


class CasualWorker(Base):
    """A coolie: someone paid by the day who does not sign in. Not a staff account."""

    __tablename__ = "casual_workers"
    __table_args__ = (
        CheckConstraint("pay_cycle IN ('daily', 'weekly')", name="ck_casual_cycle"),
    )
    id = _id()
    name = Column(String, nullable=False)
    phone = Column(String, nullable=True)
    place_id = Column(
        UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=False, index=True
    )
    day_rate = Column(Numeric(10, 2), nullable=False)
    pay_cycle = Column(String, nullable=False, default="daily", server_default="daily")
    is_active = Column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    notes = Column(String, nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class CasualPayment(Base):
    """Money handed to a coolie for the unpaid days up to a date. It is also an expense."""

    __tablename__ = "casual_payments"
    __table_args__ = (
        CheckConstraint("method IN ('cash', 'upi', 'bank')", name="ck_casual_method"),
    )
    id = _id()
    worker_id = Column(
        UUID(as_uuid=True), ForeignKey("casual_workers.id"), nullable=False, index=True
    )
    place_id = Column(UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=False)
    paid_on = Column(Date, nullable=False)
    from_date = Column(Date, nullable=False)
    upto = Column(Date, nullable=False)
    days = Column(Numeric(6, 2), nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    method = Column(String, nullable=False)
    expense_id = Column(UUID(as_uuid=True), ForeignKey("expenses.id"), nullable=False)
    till_session_id = Column(
        UUID(as_uuid=True), ForeignKey("till_sessions.id"), nullable=True
    )  # the open till the cash came out of
    paid_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    voided_at = Column(DateTime(timezone=True), nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String, nullable=True)


class CasualDay(Base):
    """One coolie, one day, one place: how much of a day, at what rate."""

    __tablename__ = "casual_days"
    __table_args__ = (
        UniqueConstraint("worker_id", "work_date", "place_id", name="uq_casual_day"),
        CheckConstraint("portion > 0 AND portion <= 2", name="ck_casual_portion"),
    )
    id = _id()
    worker_id = Column(
        UUID(as_uuid=True), ForeignKey("casual_workers.id"), nullable=False, index=True
    )
    work_date = Column(Date, nullable=False, index=True)
    place_id = Column(UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=False)
    portion = Column(Numeric(4, 2), nullable=False)  # 1 a day, 0.5 half, 1.5 and so on
    rate = Column(Numeric(10, 2), nullable=False)
    extra = Column(Numeric(10, 2), nullable=False, default=0, server_default="0")
    amount = Column(Numeric(12, 2), nullable=False)
    note = Column(String, nullable=True)
    building_id = Column(
        UUID(as_uuid=True), ForeignKey("demo_buildings.id"), nullable=True, index=True
    )  # the demolition contract the day was worked on
    marked_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    payment_id = Column(
        UUID(as_uuid=True), ForeignKey("casual_payments.id"), nullable=True, index=True
    )
