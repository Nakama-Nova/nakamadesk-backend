from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from app.db.base import Base


def _now():
    return datetime.now(timezone.utc)


class WhatsAppGateway(Base):
    """The shop's Meta WhatsApp Cloud API config (one row, id 1). Secrets are encrypted."""

    __tablename__ = "whatsapp_gateway"

    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    phone_number_id = Column(String(64), nullable=True)
    verify_token = Column(String(128), nullable=True)
    access_token_enc = Column(String, nullable=True)
    app_secret_enc = Column(String, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)


class WhatsAppSession(Base):
    """Conversation state for a WhatsApp user (keyed by normalized E.164 digits)."""

    __tablename__ = "whatsapp_sessions"

    phone = Column(String(20), primary_key=True)
    state = Column(String(40), nullable=False, default="MENU")
    context_json = Column(Text, nullable=False, default="{}")
    updated_at = Column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )
