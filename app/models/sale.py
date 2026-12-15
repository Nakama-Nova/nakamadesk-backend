import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.base import Base


class Sale(Base):
    """
    SQLAlchemy model for sales transactions.

    The primary record for client transactions, storing invoice numbers,
    totals, taxes, and payment/order status.
    """

    __tablename__ = "sales"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    invoice_number = Column(String, unique=True, index=True)
    invoice_date = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    customer_id = Column(UUID(as_uuid=True), ForeignKey("customers.id"), nullable=True)
    user_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )  # Staff who made the sale
    client_id = Column(
        UUID(as_uuid=True), unique=True, nullable=True, index=True
    )  # For idempotency

    # Where it was sold: the Shop for counter sales. Empty on sales from before locations.
    location_id = Column(
        UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=True, index=True
    )
    order_type = Column(String, default="in-store")  # in-store, online
    sub_total = Column(Numeric(10, 2), default=0.0)
    tax_total = Column(Numeric(10, 2), default=0.0)
    discount = Column(Numeric(10, 2), default=0.0)
    # GST state code the goods go to; empty on bills from before IGST
    place_of_supply = Column(String, nullable=True)
    total_amount = Column(Numeric(10, 2), default=0.0)

    # e-way bill: what the portal asks for the vehicle, and the number it gave back
    eway_bill_no = Column(String, nullable=True)
    eway_vehicle_no = Column(String, nullable=True)
    eway_distance_km = Column(Integer, nullable=True)
    eway_to_state = Column(String, nullable=True)  # GST state code, if not the buyer's

    payment_status = Column(String, default="pending")  # pending, paid, partial
    payment_method = Column(String, nullable=True)  # cash, upi, card, online
    order_status = Column(
        String, default="completed"
    )  # draft, confirmed, shipped, delivered, cancelled

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    items = relationship("SaleItem", back_populates="sale")
    customer = relationship("Customer")
    user = relationship("User")
    payments = relationship(
        "SalePayment",
        back_populates="sale",
        order_by="SalePayment.created_at",
        cascade="all, delete-orphan",
    )
    returns = relationship(
        "SaleReturn", back_populates="sale", order_by="SaleReturn.created_at.desc()"
    )
    # The order this bill was made from; none once the bill is cancelled.
    # Set through Order.sale_id, never from here.
    source_order = relationship(
        "Order", foreign_keys="Order.sale_id", uselist=False, viewonly=True
    )

    @property
    def discount_not_on_lines(self):
        """The discount still to be shared over the lines: only on older bills, whose
        line totals are from before the discount."""
        if any(line.discount is not None for line in self.items):
            return Decimal("0")
        return Decimal(self.discount or 0)

    # --- money, derived from the payment rows and the credit notes -------------

    @property
    def live_payments(self):
        return [p for p in self.payments if p.voided_at is None]

    @property
    def amount_paid(self):
        """Sum of un-voided payments. A bill made from an order has none of its own:
        the money is on the order (and goes with it if the bill is cancelled). A bill
        from before payment rows existed has none either: it counts as fully paid when
        it was marked paid, else nothing is known."""
        if not self.payments:
            if self.order_type == "order":
                if self.source_order is not None:
                    return Decimal(self.source_order.advance_paid or 0)
                if self.order_status == "cancelled":
                    return Decimal("0.00")
            return (
                Decimal(self.total_amount or 0)
                if self.payment_status == "paid"
                else Decimal("0.00")
            )
        return sum((Decimal(p.amount) for p in self.live_payments), Decimal("0.00"))

    @property
    def store_credit_total(self):
        """Credit notes settled as store credit. Nothing was handed back, so they count
        towards the bill like a payment. A refund in money is not counted: that money
        went out again, and what the customer paid net of it is what is left."""
        return sum(
            (
                Decimal(r.refund_amount)
                for r in self.returns
                if r.refund_method == "store_credit"
            ),
            Decimal("0.00"),
        )

    @property
    def balance_due(self):
        """What the customer still owes: the bill, less what they paid and less the
        store credit they were given for goods returned."""
        return max(
            Decimal(self.total_amount or 0)
            - self.amount_paid
            - self.store_credit_total,
            Decimal("0.00"),
        )

    @property
    def returned_total(self):
        return sum((Decimal(r.refund_amount) for r in self.returns), Decimal("0.00"))

    @property
    def returned_quantities(self):
        out = {}
        for r in self.returns:
            for line in r.items:
                out[line.sale_item_id] = out.get(line.sale_item_id, 0) + line.quantity
        return out
