"""Employee details the PF, ESI and tax papers need, who has accepted the staff notice, and
the owner's outgoing alert mail."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base


def _now():
    return datetime.now(timezone.utc)


class StaffDetails(Base):
    """One person's joining details. Only the last four digits of Aadhaar are kept."""

    __tablename__ = "staff_details"

    user_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    date_of_birth = Column(Date, nullable=True)
    gender = Column(String, nullable=True)
    father_or_spouse = Column(String, nullable=True)
    marital_status = Column(String, nullable=True)
    aadhaar_last4 = Column(String(4), nullable=True)
    pan = Column(String(10), nullable=True)
    uan = Column(String(12), nullable=True)  # PF universal account number
    esi_number = Column(String(17), nullable=True)
    bank_account_number = Column(String(20), nullable=True)
    ifsc = Column(String(11), nullable=True)
    nominee_name = Column(String, nullable=True)
    nominee_relation = Column(String, nullable=True)
    nominee_date_of_birth = Column(Date, nullable=True)
    updated_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class NoticeAcceptance(Base):
    """A person accepted one version of the staff notice."""

    __tablename__ = "notice_acceptances"

    user_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    version = Column(String, primary_key=True)
    accepted_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class OwnerMail(Base):
    """An alert or digest waiting to be emailed to the owner (or already sent)."""

    __tablename__ = "owner_mail"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    kind = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    dedupe = Column(String, nullable=True, unique=True)  # the same news is sent once
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    sent_at = Column(DateTime(timezone=True), nullable=True, index=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    try_after = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(String, nullable=True)
