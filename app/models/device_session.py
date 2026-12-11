import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


def _now():
    return datetime.now(timezone.utc)


class DeviceSession(Base):
    """
    One device that stays signed in. Only hashes of its refresh token are kept.
    `previous_hash` is the token before the current one, still accepted so a reply
    lost on the way does not sign the person out.
    """

    __tablename__ = "device_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash = Column(String(64), nullable=False)
    previous_hash = Column(String(64), nullable=True)
    token_version = Column(Integer, nullable=False)  # the user's, when it was made
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    used_at = Column(DateTime(timezone=True), nullable=False, default=_now)
