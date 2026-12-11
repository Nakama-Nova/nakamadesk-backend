import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    Sequence,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base
from app.models.enums import UserRole


class User(Base):
    """
    SQLAlchemy model for system users and workforce.

    Manages authentication credentials, Role-Based Access Control (RBAC) levels,
    and profile data for both administrative staff and field workers.
    """

    __tablename__ = "users"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    username = Column(String, unique=True, index=True, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    full_name = Column(String, nullable=True)
    phone = Column(String, nullable=True)
    role = Column(
        String, nullable=False, default=UserRole.WORKER
    )  # owner, manager, sales, achari, worker, artisan, accountant
    status = Column(String, default="active")  # active, inactive, suspended
    is_active = Column(Boolean, default=True)
    base_daily_wage = Column(Numeric(10, 2), default=0.0)
    overtime_rate_per_hour = Column(Numeric(10, 2), nullable=True)
    # Bumped on password change/reset, role change and switch-off; a token carries the
    # number it was issued under, so bumping it ends every session of this user at once.
    token_version = Column(Integer, nullable=False, default=0, server_default=text("0"))
    # Who this person reports to (set by the owner; see team_service). Empty = top of the
    # chart. Switching the boss off or deleting them leaves their people unassigned.
    reports_to_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # HR (see wage_service): daily, weekly, monthly or hourly; pay_amount is the rate for
    # that type; base_daily_wage stays the daily rate in force so older screens work.
    pay_type = Column(String, nullable=False, default="daily", server_default="daily")
    employment = Column(
        String, nullable=False, default="full_time", server_default="full_time"
    )
    pay_amount = Column(Numeric(12, 2), nullable=True)
    # weekly/monthly pay in full for every day, whether or not attendance is marked (an owner)
    paid_without_attendance = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    shift_id = Column(
        UUID(as_uuid=True),
        ForeignKey("shifts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    joining_date = Column(Date, nullable=True)
    # Where this person works (empty = no home place: only everywhere-rights see them).
    plant_unit_id = Column(
        UUID(as_uuid=True),
        ForeignKey("plant_units.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # sha256 of the code printed as a QR on their ID card (staff_card_service); the code
    # itself is never stored. Empty = no card issued.
    card_hash = Column(String, unique=True, nullable=True)
    last_working_date = Column(Date, nullable=True)
    address = Column(String, nullable=True)
    emergency_contact_name = Column(String, nullable=True)
    emergency_contact_phone = Column(String, nullable=True)
    pay_upi = Column(String, nullable=True)
    id_proof_type = Column(String, nullable=True)
    id_proof_last4 = Column(String(4), nullable=True)  # never the full number
    # The number printed on the ID card and payslips (VS-0001), given once, never reused.
    staff_code = Column(String, unique=True, index=True, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    # Two-step sign-in (two_step_service): the key is encrypted, recovery codes are hashed.
    totp_secret = Column(String, nullable=True)
    totp_enabled_at = Column(DateTime(timezone=True), nullable=True)
    totp_last_step = Column(BigInteger, nullable=True)
    totp_recovery = Column(String, nullable=True)

    @property
    def two_step(self) -> bool:
        return self.totp_enabled_at is not None


# the counter behind staff_code (created with the table in tests, by the migration live)
Sequence("staff_code_seq", metadata=Base.metadata)
