import uuid

from sqlalchemy import Column, Date, DateTime, ForeignKey, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base


class DeliveryChallan(Base):
    """
    The paper that travels with goods when no tax invoice goes with them: a delivery, work
    sent out to a carver or polisher, stock moved between places, goods on approval. It
    moves no stock and no money. A wrong one is cancelled and stays on record.
    """

    __tablename__ = "delivery_challans"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    number = Column(String, unique=True, index=True, nullable=False)
    issued_on = Column(Date, nullable=False, index=True)
    reason = Column(String, nullable=False)
    party_name = Column(String, nullable=False)
    party_phone = Column(String)
    party_address = Column(Text)
    party_gstin = Column(String)
    vehicle_no = Column(String)
    driver_name = Column(String)
    notes = Column(Text)
    # [{description, quantity, unit, value}]
    lines = Column(JSONB, nullable=False)
    letterhead = Column(JSONB, nullable=False)
    sale_id = Column(UUID(as_uuid=True), ForeignKey("sales.id", ondelete="SET NULL"))
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    cancelled_at = Column(DateTime(timezone=True))
    cancel_reason = Column(String)
