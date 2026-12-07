from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


def _now():
    return datetime.now(timezone.utc)


class PushDevice(Base):
    """One signed-in phone that can be woken: its Firebase address and whose it is."""

    __tablename__ = "push_devices"
    token = Column(String, primary_key=True)
    user_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    # news after this moment has not woken the phone yet
    checked_at = Column(DateTime(timezone=True), nullable=False, default=_now)
