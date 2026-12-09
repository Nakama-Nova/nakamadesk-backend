import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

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
    One attempt to pay online through Razorpay.

    An order paid on the website: `order_id`, and `gateway_order_id` is the Razorpay order.
    `payment_id` is filled once the money is on the order, so it is recorded only once.

    A bill paid at the counter: no `order_id`, and `gateway_order_id` is the payment link.
    `payment_id` is filled when Razorpay says it is paid, `sale_id` when the bill is made.
    """

    __tablename__ = "online_payments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    gateway_order_id = Column(String(64), nullable=False, unique=True)
    order_id = Column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    sale_id = Column(
        UUID(as_uuid=True), ForeignKey("sales.id", ondelete="SET NULL"), nullable=True
    )
    sale = relationship("Sale")  # so a new bill is written before it is pointed at
    created_by = Column(UUID(as_uuid=True), nullable=True)  # who took it at the counter
    amount = Column(Numeric(12, 2), nullable=False)
    payment_id = Column(String(64), nullable=True, unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
