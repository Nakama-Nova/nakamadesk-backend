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
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.base import Base


class Purchase(Base):
    """
    SQLAlchemy model for procurement transactions.

    Tracks purchases from suppliers, including invoice details, totals,
    and payment status.
    """

    __tablename__ = "purchases"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    invoice_number = Column(String, unique=True, index=True, nullable=True)
    purchase_date = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id"))
    total_amount = Column(Numeric(10, 2), default=0.0)
    tax_total = Column(Numeric(10, 2), default=0.0)

    # Day 2 additions — purchase lifecycle and type
    status = Column(String, default="pending")  # pending | confirmed | cancelled
    purchase_type = Column(
        String, default="tax_invoice"
    )  # tax_invoice | purchase_voucher
    is_itc_eligible = Column(Boolean, default=True)
    notes = Column(Text, nullable=True)

    payment_status = Column(String, default="pending")  # pending, paid, partial
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    items = relationship("PurchaseItem", back_populates="purchase", lazy="selectin")
    supplier = relationship("Supplier")
    payments = relationship(
        "SupplierPayment", lazy="selectin", order_by="SupplierPayment.created_at"
    )


class SupplierPayment(Base):
    """Money paid to a supplier against one purchase. Never edited or deleted: a wrong
    one is voided and entered again."""

    __tablename__ = "supplier_payments"
    __table_args__ = (CheckConstraint("amount > 0", name="ck_supplier_payment_amount"),)

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    purchase_id = Column(
        UUID(as_uuid=True), ForeignKey("purchases.id"), nullable=False, index=True
    )
    paid_on = Column(Date, nullable=False, index=True)
    amount = Column(Numeric(12, 2), nullable=False)
    method = Column(String, nullable=False, default="cash", server_default="cash")
    note = Column(String, nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    voided_at = Column(DateTime, nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String, nullable=True)
