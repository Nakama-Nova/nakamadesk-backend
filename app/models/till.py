import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


def _now():
    return datetime.now(timezone.utc)


class TillSession(Base):
    """
    One cashier's shift at a counter: opened with a counted float, closed with a counted
    drawer. A place has at most one open session (its till). Closing freezes the Z-report
    (the figures as they were) so a later change to a bill cannot rewrite the day.
    """

    __tablename__ = "till_sessions"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'closed')", name="ck_till_sessions_status"),
        # one open till per place
        Index(
            "uq_till_sessions_one_open",
            "plant_unit_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index("ix_till_sessions_place_opened", "plant_unit_id", "opened_at"),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    plant_unit_id = Column(
        UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=False
    )
    status = Column(String, nullable=False, default="open", server_default="open")
    opened_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    opened_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    opening_float = Column(Numeric(12, 2), nullable=False, default=0)
    closed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    counted_cash = Column(Numeric(12, 2), nullable=True)
    expected_cash = Column(Numeric(12, 2), nullable=True)
    variance = Column(Numeric(12, 2), nullable=True)  # counted - expected
    count_breakdown = Column(JSON, nullable=True)  # {"500": 3, "100": 12}
    close_note = Column(String, nullable=True)
    report = Column(JSON, nullable=True)  # the frozen Z-report


class CashMovement(Base):
    """Cash put into or taken out of the drawer outside a sale (float top-up, petty cash, bank drop)."""

    __tablename__ = "till_cash_movements"
    __table_args__ = (
        CheckConstraint("kind IN ('pay_in', 'pay_out')", name="ck_till_cash_kind"),
        CheckConstraint("amount > 0", name="ck_till_cash_amount"),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    session_id = Column(
        UUID(as_uuid=True),
        ForeignKey("till_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind = Column(String, nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    reason = Column(String, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
