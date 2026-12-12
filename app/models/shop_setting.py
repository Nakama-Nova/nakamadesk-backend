from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base


class ShopSetting(Base):
    """What was filled in on one settings form. Only filled-in values are kept; a value
    that is not here takes the built-in one (app/services/shop_settings.py)."""

    __tablename__ = "shop_settings"

    key = Column(String(40), primary_key=True)  # the form's name: "policy", "payments"
    values = Column(JSONB, nullable=False, default=dict)
    updated_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
