import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


def _id():
    return Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def _now():
    return datetime.now(timezone.utc)


class StaffCredential(Base):
    """One way a person proves who they are at a reader: the QR on their card (kind "qr")
    or the chip in it (kind "rfid"). Only a hash of the secret / chip number is kept.
    A person may hold several (a card and a spare); a lost one is revoked, never deleted,
    so the entry log still points at it."""

    __tablename__ = "staff_credentials"
    __table_args__ = (
        UniqueConstraint("kind", "hash", name="uq_staff_credentials_kind_hash"),
        CheckConstraint("kind IN ('qr', 'rfid')", name="ck_staff_credentials_kind"),
    )
    id = _id()
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind = Column(String, nullable=False)
    hash = Column(String, nullable=False)
    label = Column(String, nullable=True)  # "blue card", the last 4 of a chip number...
    created_at = Column(DateTime, default=_now)
    revoked_at = Column(DateTime, nullable=True)


class AccessReader(Base):
    """A scanner that posts cards to /access/scan with its own secret token (stored as a
    hash). It stands at one place; what it scans counts there."""

    __tablename__ = "access_readers"
    id = _id()
    name = Column(String, unique=True, nullable=False)
    plant_unit_id = Column(
        UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=False, index=True
    )
    token_hash = Column(String, unique=True, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default="true")
    last_seen_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_now)


class AccessEvent(Base):
    """Every scan, allowed or not: who, where, what happened."""

    __tablename__ = "access_events"
    id = _id()
    reader_id = Column(
        UUID(as_uuid=True), ForeignKey("access_readers.id"), nullable=False, index=True
    )
    user_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    credential_id = Column(
        UUID(as_uuid=True), ForeignKey("staff_credentials.id"), nullable=True
    )
    kind = Column(String, nullable=False)
    # marked, already_marked, unknown, revoked, inactive, error
    result = Column(String, nullable=False, index=True)
    at = Column(DateTime, default=_now, index=True)
