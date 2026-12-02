import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, Integer, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base


class ActivityLog(Base):
    """
    One thing somebody did: a change they asked the server for, or a sign-in. Written by
    app/core/activity after the reply is made. No request bodies, so no passwords or codes.
    user_id has no foreign key: the line stays whatever happens to the account.
    """

    __tablename__ = "activity_log"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    at = Column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        default=lambda: datetime.now(timezone.utc),
    )
    user_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    who = Column(String, nullable=True)  # the username, or what was typed at sign-in
    action = Column(String, nullable=False)  # "Create sale"
    method = Column(String, nullable=False)
    path = Column(String, nullable=False)  # the route, e.g. /sales/{sale_id}
    target = Column(String, nullable=True)  # the ids in the address
    # what was sent with the change, with passwords, codes and tokens blanked out
    details = Column(JSONB, nullable=True)
    status = Column(Integer, nullable=False)
    ip = Column(String, nullable=True)
    device_id = Column(String, nullable=True)
    device_name = Column(String, nullable=True)
    place_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    latitude = Column(Numeric(9, 6), nullable=True)  # only when the device sends it
    longitude = Column(Numeric(9, 6), nullable=True)


class ActivityDevice(Base):
    """A computer or phone seen in the log, and the place the owner says it sits at."""

    __tablename__ = "activity_devices"

    device_id = Column(String, primary_key=True)
    name = Column(String, nullable=True)
    place_id = Column(UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=True)
    last_seen = Column(DateTime(timezone=True), nullable=True)
