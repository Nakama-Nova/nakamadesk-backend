"""
SQLAlchemy model for workshop progress photos attached to customer orders.

Staff (or workshop artisans) upload stage photos as a custom or production
order moves through timber selection, carving, finishing, polishing, and
ready-for-dispatch. Shown on the storefront /track timeline.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, String, func, text
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


class OrderProgressPhoto(Base):
    __tablename__ = "order_progress_photos"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    order_id = Column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stage = Column(String(40), nullable=False)
    note = Column(String(300), nullable=True)
    storage_key = Column(String(255), nullable=False)
    uploaded_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
