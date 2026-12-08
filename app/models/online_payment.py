import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


def _now():
    return datetime.now(timezone.utc)


class PaymentGateway(Base):
    """The shop's Razorpay account (one row, id 1). Both secrets are kept encrypted."""

    __tablename__ = "payment_gateway"

    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    key_id = Column(String(64), nullable=True)
    key_secret_enc = Column(String, nullable=True)
    webhook_secret_enc = Column(String, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)


class OnlinePayment(Base):
    """
    One attempt to pay an order online: the Razorpay order we opened for it.
    `payment_id` is filled once the money is on the order, so it is recorded only once.
    """

    __tablename__ = "online_payments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    gateway_order_id = Column(String(64), nullable=False, unique=True)
    order_id = Column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    amount = Column(Numeric(12, 2), nullable=False)
    payment_id = Column(String(64), nullable=True, unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
