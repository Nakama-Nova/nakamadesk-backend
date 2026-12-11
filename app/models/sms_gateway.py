from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String

from app.db.base import Base


class SmsGateway(Base):
    """The shop's SMS company and DLT details (one row, id 1). The key is encrypted."""

    __tablename__ = "sms_gateway"

    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    api_url = Column(String(1000), nullable=True)
    api_secret_enc = Column(String, nullable=True)
    sender_id = Column(String(11), nullable=True)
    entity_id = Column(String(30), nullable=True)
    template_id = Column(String(30), nullable=True)
    otp_template = Column(String(300), nullable=True)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
