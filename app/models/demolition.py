import uuid
from datetime import datetime, timezone

from sqlalchemy import (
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
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base

# the counter behind building codes (created with the table in tests, by the migration live)
Sequence("demo_building_seq", metadata=Base.metadata)


def _id():
    return Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def _now():
    return datetime.now(timezone.utc)


def _building():
    return Column(
        UUID(as_uuid=True), ForeignKey("demo_buildings.id"), nullable=False, index=True
    )


def _by():
    return Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)


class DemoBuilding(Base):
    """One old building taken down under a contract, government or private."""

    __tablename__ = "demo_buildings"
    __table_args__ = (
        CheckConstraint(
            "client_kind IN ('government', 'private')", name="ck_demo_kind"
        ),
        CheckConstraint(
            "direction IN ('we_pay', 'they_pay')", name="ck_demo_direction"
        ),
        CheckConstraint(
            "status IN ('quoting', 'won', 'working', 'cleared', 'closed')",
            name="ck_demo_status",
        ),
    )
    id = _id()
    code = Column(String, nullable=False, unique=True)
    name = Column(String, nullable=False)
    client_kind = Column(String, nullable=False)
    client_name = Column(String, nullable=True)
    contact = Column(String, nullable=True)
    address = Column(String, nullable=True)
    order_no = Column(String, nullable=True)  # tender or work order
    agreement_date = Column(Date, nullable=True)
    deadline = Column(Date, nullable=True)
    direction = Column(String, nullable=False)  # who pays whom the agreed amount
    agreed_amount = Column(Numeric(14, 2), nullable=False, default=0)
    status = Column(String, nullable=False, default="won", server_default="won")
    place_id = Column(
        UUID(as_uuid=True), ForeignKey("plant_units.id"), nullable=False, index=True
    )  # who manages it
    tax_note = Column(String, nullable=True)  # what the accountant said
    about = Column(Text, nullable=True)  # a short account of the building
    latitude = Column(Numeric(9, 6), nullable=True)  # where it stands
    longitude = Column(Numeric(9, 6), nullable=True)
    notes = Column(String, nullable=True)
    created_by = _by()
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class DemoDue(Base):
    """An instalment that is expected on a date."""

    __tablename__ = "demo_dues"
    __table_args__ = (CheckConstraint("amount > 0", name="ck_demo_due_amount"),)
    id = _id()
    building_id = _building()
    due_date = Column(Date, nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)
    note = Column(String, nullable=True)


class DemoPayment(Base):
    """Money that moved for the contract: the price or fee, a deposit, or its refund."""

    __tablename__ = "demo_payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_demo_pay_amount"),
        CheckConstraint(
            "purpose IN ('price', 'deposit', 'deposit_refund')", name="ck_demo_purpose"
        ),
    )
    id = _id()
    building_id = _building()
    paid_on = Column(Date, nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)
    purpose = Column(String, nullable=False)
    method = Column(String, nullable=False)
    reference = Column(String, nullable=True)
    expense_id = Column(UUID(as_uuid=True), ForeignKey("expenses.id"), nullable=True)
    created_by = _by()
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    voided_at = Column(DateTime(timezone=True), nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String, nullable=True)


class DemoCost(Base):
    """Money spent on the work (coolies are counted from their marked days)."""

    __tablename__ = "demo_costs"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_demo_cost_amount"),
        CheckConstraint(
            "kind IN ('load', 'machine', 'permit', 'fuel', 'food', 'other')",
            name="ck_demo_cost_kind",
        ),
    )
    id = _id()
    building_id = _building()
    spent_on = Column(Date, nullable=False)
    kind = Column(String, nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)
    payee = Column(String, nullable=True)
    method = Column(String, nullable=False)
    vehicle_no = Column(String, nullable=True)  # for a load
    trips = Column(Integer, nullable=True)
    note = Column(String, nullable=True)
    expense_id = Column(UUID(as_uuid=True), ForeignKey("expenses.id"), nullable=False)
    created_by = _by()
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    voided_at = Column(DateTime(timezone=True), nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String, nullable=True)


class DemoRecovered(Base):
    """Something that came out of the building, and what became of it."""

    __tablename__ = "demo_recovered"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_demo_rec_quantity"),
        CheckConstraint(
            "state IN ('at_site', 'in_yard', 'in_depot', 'sold', 'used', 'written_off')",
            name="ck_demo_rec_state",
        ),
    )
    id = _id()
    building_id = _building()
    kind = Column(String, nullable=False)
    wood = Column(String, nullable=True)
    description = Column(String, nullable=True)
    quantity = Column(Numeric(12, 3), nullable=False)
    unit = Column(String, nullable=False)
    estimated_value = Column(Numeric(14, 2), nullable=False, default=0)
    state = Column(String, nullable=False, default="at_site", server_default="at_site")
    sold_on = Column(Date, nullable=True)
    sold_amount = Column(Numeric(14, 2), nullable=True)  # before tax
    sold_tax = Column(Numeric(14, 2), nullable=True)
    buyer = Column(String, nullable=True)
    sale_reference = Column(String, nullable=True)  # the bill or receipt number
    sale_basis = Column(String, nullable=True)  # weight, load or piece
    weight_kg = Column(Numeric(12, 3), nullable=True)  # from the weighbridge
    weigh_slip = Column(String, nullable=True)
    # the lot it became in the timber depot, and what it was before a counter bill sold it
    timber_lot_id = Column(
        UUID(as_uuid=True), ForeignKey("timber_lots.id", use_alter=True), nullable=True
    )
    state_before = Column(String, nullable=True)
    created_by = _by()
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class DemoPhoto(Base):
    """A picture of a building, or of something that came out of it. The bytes are private."""

    __tablename__ = "demo_photos"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('before', 'during', 'after', 'item', 'paper')",
            name="ck_demo_photo_stage",
        ),
    )
    id = _id()
    building_id = _building()
    stage = Column(String, nullable=False)
    caption = Column(String, nullable=True)
    storage_key = Column(String, nullable=False)
    content_type = Column(String, nullable=False)
    size = Column(Integer, nullable=False)
    digest = Column(String(64), nullable=False)  # the same picture is kept once
    taken_at = Column(DateTime, nullable=True)  # the phone's own clock
    place_from = Column(String, nullable=True)  # file, stamp (read off it) or typed
    latitude = Column(Numeric(9, 6), nullable=True)
    longitude = Column(Numeric(9, 6), nullable=True)
    created_by = _by()
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class DemoAgreement(Base):
    """The written agreement with a private party. The owner approves and signs it."""

    __tablename__ = "demo_agreements"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'pending', 'approved', 'signed', 'cancelled')",
            name="ck_demo_agreement_status",
        ),
    )
    id = _id()
    building_id = _building()
    number = Column(String, nullable=False, unique=True)
    status = Column(String, nullable=False, default="draft", server_default="draft")
    title = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    prepared_by = _by()
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    submitted_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    preparer_signature_key = Column(String, nullable=True)  # a copy, taken on submit
    approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approver_signature_key = Column(String, nullable=True)  # a copy, taken on approval
    payload = Column(JSONB, nullable=True)  # letterhead and names as approved
    return_note = Column(String, nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancel_reason = Column(String, nullable=True)
    signed_on = Column(Date, nullable=True)  # when both sides signed the printout
    signed_files = Column(JSONB, nullable=False, default=list, server_default="[]")


class UserSignature(Base):
    """A person's own signature picture; only they can see or use it."""

    __tablename__ = "user_signatures"
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    storage_key = Column(String, nullable=False)
    uploaded_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class DemoPartner(Base):
    """Someone whose money is in one building: a partner (a fixed percentage, or in
    proportion to the money put in) or a lender. The 'ours' row holds our own money."""

    __tablename__ = "demo_partners"
    __table_args__ = (
        CheckConstraint(
            "(kind = 'percent' AND share_percent > 0 AND share_percent < 100) OR "
            "(kind IN ('invested', 'debt', 'ours') AND share_percent IS NULL)",
            name="ck_demo_partner_terms",
        ),
        Index(
            "uq_demo_partner_ours",
            "building_id",
            unique=True,
            postgresql_where=text("kind = 'ours'"),
        ),
    )
    id = _id()
    building_id = _building()
    name = Column(String, nullable=False)
    kind = Column(String, nullable=False, default="percent", server_default="percent")
    share_percent = Column(Numeric(5, 2), nullable=True)
    created_by = _by()
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class DemoPartnerMoney(Base):
    """Money a partner gave us for the building ('in') or we gave them ('out')."""

    __tablename__ = "demo_partner_money"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_demo_partner_amount"),
        CheckConstraint("direction IN ('in', 'out')", name="ck_demo_partner_direction"),
    )
    expense_id = None  # never an expense; lets demolition_service.void() handle it
    id = _id()
    building_id = _building()
    partner_id = Column(
        UUID(as_uuid=True), ForeignKey("demo_partners.id"), nullable=False, index=True
    )
    paid_on = Column(Date, nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)
    direction = Column(String, nullable=False)
    method = Column(String, nullable=False)
    note = Column(String, nullable=True)
    created_by = _by()
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    voided_at = Column(DateTime(timezone=True), nullable=True)
    voided_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    void_reason = Column(String, nullable=True)
