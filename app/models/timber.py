import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Sequence,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base

# the counter behind lot codes (created with the table in tests, by the migration live)
Sequence("timber_lot_seq", metadata=Base.metadata)


def _id():
    return Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def _today():  # the day in India, also when the server's clock is UTC
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).date()


def _now():
    return datetime.now(timezone.utc)


class TimberSpecies(Base):
    """Teak, rosewood, sal...: the kinds of wood the depot holds."""

    __tablename__ = "timber_species"
    id = _id()
    name = Column(String, nullable=False, unique=True)
    local_name = Column(String, nullable=True)
    is_active = Column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class TimberGrade(Base):
    """Quality of a lot (Premium, A, B...). Lower sort_order shows first."""

    __tablename__ = "timber_grades"
    id = _id()
    name = Column(String, nullable=False, unique=True)
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")
    is_active = Column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class TimberLot(Base):
    """
    One lot of timber in the yard: logs, or sawn pieces of one size. Volume is in cubic feet
    (cft), worked out from the measurements by app/services/timber_service. The lot keeps the
    pieces and volume it was received with; what is left comes from the movement ledger.
    """

    __tablename__ = "timber_lots"
    __table_args__ = (
        CheckConstraint("form IN ('log', 'sawn')", name="ck_timber_lots_form"),
        CheckConstraint(
            "seasoning IN ('green', 'air_dried', 'kiln_dried')",
            name="ck_timber_lots_seasoning",
        ),
        CheckConstraint(
            "status IN ('in_stock', 'used_up', 'written_off')",
            name="ck_timber_lots_status",
        ),
        CheckConstraint("pieces >= 0", name="ck_timber_lots_pieces"),
        Index("ix_timber_lots_place_status", "place_id", "status"),
    )
    id = _id()
    lot_code = Column(String, nullable=False, unique=True, index=True)
    species_id = Column(
        UUID(as_uuid=True), ForeignKey("timber_species.id"), nullable=False
    )
    grade_id = Column(UUID(as_uuid=True), ForeignKey("timber_grades.id"), nullable=True)
    form = Column(String, nullable=False)
    # measurements of one piece: sawn uses length, width, thickness; a log uses length and girth
    length_ft = Column(Numeric(8, 2), nullable=False)
    width_in = Column(Numeric(8, 2), nullable=True)
    thickness_in = Column(Numeric(8, 2), nullable=True)
    girth_in = Column(Numeric(8, 2), nullable=True)
    received_pieces = Column(Integer, nullable=False)
    pieces = Column(Integer, nullable=False)  # left in the yard
    received_cft = Column(Numeric(12, 3), nullable=False)
    cft = Column(Numeric(12, 3), nullable=False)  # left in the yard
    place_id = Column(UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=False)
    bay = Column(String, nullable=True)  # stack or rack inside the yard
    seasoning = Column(String, nullable=False, default="green", server_default="green")
    seasoning_changed_on = Column(Date, nullable=True)
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("suppliers.id"), nullable=True)
    permit_no = Column(
        String, nullable=True
    )  # transit permit or supplier invoice number
    permit_expiry = Column(Date, nullable=True)
    cost_total = Column(
        Numeric(14, 2), nullable=True
    )  # what the whole lot cost on receipt
    received_on = Column(Date, nullable=False, default=_today)
    status = Column(
        String, nullable=False, default="in_stock", server_default="in_stock"
    )
    notes = Column(String, nullable=True)
    # the log lot this was sawn from: that wood was paid for once, on the log
    source_lot_id = Column(
        UUID(as_uuid=True), ForeignKey("timber_lots.id"), nullable=True, index=True
    )
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class TimberMovement(Base):
    """Every change to a lot, newest last: the ledger a stock count is checked against."""

    __tablename__ = "timber_movements"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('receive', 'move', 'issue', 'adjust', 'write_off', 'seasoning', "
            "'sale', 'sale_return', 'job_return')",
            name="ck_timber_movements_kind",
        ),
    )
    id = _id()
    lot_id = Column(
        UUID(as_uuid=True), ForeignKey("timber_lots.id"), nullable=False, index=True
    )
    kind = Column(String, nullable=False)
    pieces_delta = Column(Integer, nullable=False, default=0)
    cft_delta = Column(Numeric(12, 3), nullable=False, default=0)
    from_place_id = Column(
        UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=True
    )
    to_place_id = Column(
        UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=True
    )
    note = Column(String, nullable=True)
    # the production job this wood was issued to, or came back from
    job_id = Column(
        UUID(as_uuid=True),
        ForeignKey("production_jobs.id"),
        nullable=True,
        index=True,
    )
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class TimberPrice(Base):
    """The rate we ask for a wood, before GST. No grade: every grade without its own rate."""

    __tablename__ = "timber_prices"
    __table_args__ = (
        UniqueConstraint(
            "species_id",
            "grade_id",
            "form",
            "unit",
            name="uq_timber_prices_what",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("form IN ('log', 'sawn')", name="ck_timber_prices_form"),
        CheckConstraint(
            "unit IN ('cft', 'rft', 'piece', 'kg')", name="ck_timber_prices_unit"
        ),
        CheckConstraint("rate > 0", name="ck_timber_prices_rate"),
    )
    id = _id()
    species_id = Column(
        UUID(as_uuid=True), ForeignKey("timber_species.id"), nullable=False
    )
    grade_id = Column(UUID(as_uuid=True), ForeignKey("timber_grades.id"), nullable=True)
    form = Column(String, nullable=False)
    unit = Column(String, nullable=False)
    rate = Column(Numeric(12, 2), nullable=False)
    updated_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now)
