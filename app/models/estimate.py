import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base


def _now():
    return datetime.now(timezone.utc)


def _link(table):
    return Column(
        UUID(as_uuid=True),
        ForeignKey(f"{table}.id", ondelete="SET NULL"),
        nullable=True,
    )


class Estimate(Base):
    """A price worked out before anything is agreed. `lines` is the private working;
    the customer only ever sees the quotation made from it."""

    __tablename__ = "estimates"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('timber', 'furniture', 'carving', 'demolition')",
            name="ck_estimates_kind",
        ),
        CheckConstraint(
            "status IN ('open', 'accepted', 'rejected')", name="ck_estimates_status"
        ),
    )
    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    number = Column(String, unique=True, nullable=False)  # EST-2026-27-0001
    kind = Column(String, nullable=False)
    status = Column(String, nullable=False, default="open", server_default="open")
    title = Column(String, nullable=False)
    customer_id = _link("customers")
    party_name = Column(String, nullable=False)
    party_phone = Column(String, nullable=True)
    party_address = Column(String, nullable=True)
    lines = Column(JSONB, nullable=False)
    profit_percent = Column(Numeric(6, 2), nullable=False, default=0)
    gst_percent = Column(Numeric(5, 2), nullable=False, default=0)
    quoted_amount = Column(Numeric(12, 2), nullable=True)  # typed, before GST
    direction = Column(String, nullable=True)  # demolition, with a typed amount
    valid_days = Column(Integer, nullable=False, default=15)
    notes = Column(Text, nullable=True)
    letter_id = _link("letters")  # the quotation given to the customer
    order_id = _link("orders")
    building_id = _link("demo_buildings")
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at = Column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )
