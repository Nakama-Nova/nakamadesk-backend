import uuid
from datetime import datetime, timezone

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


class SaleItem(Base):
    """
    SQLAlchemy model for individual items in a sale.

    Links inventory items to a sale record and captures the static price
    and tax amounts at the time of the transaction.
    """

    __tablename__ = "sale_items"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    sale_id = Column(UUID(as_uuid=True), ForeignKey("sales.id"), index=True)
    item_id = Column(UUID(as_uuid=True), ForeignKey("items.id"), index=True)
    quantity = Column(Integer, nullable=False)
    price_at_sale = Column(Numeric(10, 2), nullable=False)
    gst_percent = Column(Numeric(10, 2), default=0.0)
    cgst_amount = Column(Numeric(10, 2), default=0.0)
    sgst_amount = Column(Numeric(10, 2), default=0.0)
    # instead of the two above when the goods go to another state
    igst_amount = Column(Numeric(10, 2), default=0.0, server_default="0")
    total_price = Column(Numeric(10, 2), default=0.0)
    # This line's part of the bill discount, before GST, already taken off total_price
    # and the tax. Empty: no discount, or a bill from before this was kept on lines.
    discount = Column(Numeric(10, 2), nullable=True)
    # a timber line: pieces taken from one lot, billed by unit (cft, rft, piece or kg)
    timber_lot_id = Column(
        UUID(as_uuid=True), ForeignKey("timber_lots.id"), nullable=True, index=True
    )
    timber_unit = Column(String, nullable=True)
    timber_qty = Column(Numeric(12, 3), nullable=True)  # units billed at price_at_sale
    timber_charge = Column(Numeric(10, 2), nullable=True)  # cutting, planing, carriage
    timber_cft = Column(Numeric(12, 3), nullable=True)  # volume that left the lot
    # the lot made from what was cut off and stayed behind
    timber_offcut_lot_id = Column(
        UUID(as_uuid=True), ForeignKey("timber_lots.id"), nullable=True
    )
    # something recovered from a demolished building, sold on this bill
    demo_item_id = Column(
        UUID(as_uuid=True), ForeignKey("demo_recovered.id"), nullable=True, index=True
    )
    demo_qty = Column(Numeric(12, 3), nullable=True)
    # the words for a line with no catalogue product (a custom piece, other charges)
    description = Column(String, nullable=True)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    sale = relationship("Sale", back_populates="items")
    item = relationship("Item")

    @property
    def item_name(self):
        """Product name for API responses, or the line's own words for a custom piece."""
        return self.item.name if self.item else self.description
