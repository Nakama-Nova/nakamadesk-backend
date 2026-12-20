"""
Estimates for walk-in enquiries: timber, furniture, carvings and demolition.

Owner and manager only, because an estimate shows our costs and profit. The customer
gets the quotation letter made from it, which shows prices alone.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.letters import QuotationIn, QuotationLine
from app.db.deps import get_db, get_uow
from app.iam import service as iam
from app.iam.service import require
from app.models.customer import Customer
from app.models.demolition import DemoBuilding
from app.models.estimate import Estimate
from app.models.letter import Letter
from app.models.plant_unit import PlantUnit
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.services import (
    demolition_service,
    estimate_service,
    letter_service,
    shop_settings,
)
from app.services.profit_service import india_today
from app.utils.paging import Page

router = APIRouter(prefix="/estimates", tags=["Estimates"])

READ, WRITE = "sales:estimate:read", "sales:estimate:write"
Kind = Literal["timber", "furniture", "carving", "demolition"]
Status = Literal["open", "accepted", "rejected"]
Direction = Literal["we_pay", "they_pay"]

DEMOLITION_TERMS = {
    "we_pay": [
        "This is what we will pay for the building and the material in it.",
        "We take it down and clear the site.",
    ],
    "they_pay": [
        "This is our charge to take the building down.",
        "The material recovered becomes ours.",
    ],
}


class LineIn(BaseModel):
    section: Literal[
        "wood",
        "labour",
        "carving",
        "hardware",
        "finish",
        "transport",
        "machine",
        "permit",
        "other",
        "recovered",
    ] = "other"
    description: Optional[str] = Field(default=None, max_length=200)
    quantity: Decimal = Field(default=Decimal(1), gt=0, max_digits=10, decimal_places=3)
    unit: str = Field(default="pc", min_length=1, max_length=20)
    rate: Optional[Decimal] = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    piece: Optional[str] = Field(default=None, max_length=120)
    species_id: Optional[UUID] = None
    grade_id: Optional[UUID] = None
    form: Optional[Literal["log", "sawn"]] = None


class EstimateIn(BaseModel):
    kind: Kind
    title: str = Field(min_length=3, max_length=200)
    customer_id: Optional[UUID] = None
    party_name: Optional[str] = Field(default=None, max_length=120)
    party_phone: Optional[str] = Field(default=None, max_length=40)
    party_address: Optional[str] = Field(default=None, max_length=300)
    lines: List[LineIn] = Field(min_length=1, max_length=40)
    profit_percent: Decimal = Field(default=Decimal(0), ge=0, le=1000, decimal_places=2)
    gst_percent: Decimal = Field(default=Decimal(0), ge=0, le=28, decimal_places=2)
    quoted_amount: Optional[Decimal] = Field(
        default=None, ge=0, max_digits=10, decimal_places=2
    )
    direction: Optional[Direction] = None
    valid_days: Optional[int] = Field(default=None, ge=1, le=365)  # None: usual
    notes: Optional[str] = Field(default=None, max_length=1000)
    building_id: Optional[UUID] = None


class LineOut(LineIn):
    amount: Decimal


class EstimateOut(EstimateIn):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    number: str
    status: Status
    lines: List[LineOut]
    cost: Decimal
    price: Decimal
    gst_amount: Decimal
    total: Decimal
    expected_profit: Decimal
    letter_id: Optional[UUID] = None
    order_id: Optional[UUID] = None
    created_at: datetime


class AcceptIn(BaseModel):
    expected_delivery: Optional[date] = None  # furniture and carving
    place_id: Optional[UUID] = None  # a new demolition building
    client_kind: Optional[Literal["government", "private"]] = None


def _out(e: Estimate) -> dict:
    worked = estimate_service.figures(e)
    worked.pop("rows")
    return {
        **{c.name: getattr(e, c.name) for c in Estimate.__table__.columns},
        **worked,
        # what was asked for, not the 0 that applies when we are the ones paying
        "gst_percent": e.gst_percent,
        "lines": [{**x, "amount": estimate_service.amount(x)} for x in e.lines],
    }


def _values(db: Session, body: EstimateIn) -> dict:
    """The columns an add or an edit writes."""
    values = body.model_dump(exclude={"lines"})
    values["valid_days"] = body.valid_days or shop_settings.value(
        db, "quotation", "valid_days"
    )
    customer = None
    if body.customer_id:
        customer = db.get(Customer, body.customer_id)
        if not customer:
            raise HTTPException(404, "Customer not found")
    for field in ("name", "phone", "address"):
        key = f"party_{field}"
        values[key] = values[key] or getattr(customer, field, None)
    if not values["party_name"]:
        raise HTTPException(422, "Say who the estimate is for")
    if body.building_id:
        if body.kind != "demolition" or not db.get(DemoBuilding, body.building_id):
            raise HTTPException(422, "That demolition building does not exist")
    values["lines"] = estimate_service.resolve_lines(
        db, body.kind, [x.model_dump(mode="json") for x in body.lines]
    )
    return values


def _saved(uow: AbstractUnitOfWork, e: Estimate) -> dict:
    uow.commit()
    uow.refresh(e)
    return _out(e)


@router.post("", response_model=EstimateOut, status_code=201)
def add_estimate(
    body: EstimateIn,
    user: User = Depends(require(WRITE)),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    with uow:
        db = uow.session
        today = india_today()
        e = Estimate(
            number=letter_service.numbered(db, "EST", today),
            created_by=user.id,
            **_values(db, body),
        )
        db.add(e)
        return _saved(uow, e)


@router.get("", response_model=List[EstimateOut])
def list_estimates(
    kind: Optional[Kind] = None,
    status: Optional[Status] = None,
    page: Page = Depends(),
    user: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    q = db.query(Estimate)
    if kind:
        q = q.filter(Estimate.kind == kind)
    if status:
        q = q.filter(Estimate.status == status)
    q = q.order_by(Estimate.created_at.desc(), Estimate.id)
    return [_out(e) for e in page.apply(q).all()]


@router.get("/{estimate_id}", response_model=EstimateOut)
def get_estimate(
    estimate_id: UUID,
    user: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    e = db.get(Estimate, estimate_id)
    if not e:
        raise HTTPException(404, "Estimate not found")
    return _out(e)


@router.put("/{estimate_id}", response_model=EstimateOut)
def edit_estimate(
    estimate_id: UUID,
    body: EstimateIn,
    user: User = Depends(require(WRITE)),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    with uow:
        e = estimate_service.lock(uow.session, estimate_id)
        estimate_service.require_open(e)
        for field, value in _values(uow.session, body).items():
            setattr(e, field, value)
        return _saved(uow, e)


@router.post("/{estimate_id}/reject", response_model=EstimateOut)
def reject_estimate(
    estimate_id: UUID,
    user: User = Depends(require(WRITE)),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    with uow:
        e = estimate_service.lock(uow.session, estimate_id)
        estimate_service.require_open(e)
        e.status = "rejected"
        return _saved(uow, e)


@router.post("/{estimate_id}/quotation", response_model=EstimateOut, status_code=201)
def make_quotation(
    estimate_id: UUID,
    user: User = Depends(require(WRITE)),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Make the customer's quotation letter (`/letters/{letter_id}/pdf` prints it).
    Making it again after an edit rewrites the same letter, keeping its number."""
    with uow:
        db = uow.session
        if not iam.allowed(db, user, "letters:quotation:issue"):
            raise HTTPException(403, "Missing permission: letters:quotation:issue")
        e = estimate_service.lock(db, estimate_id)
        estimate_service.require_open(e)
        worked = estimate_service.figures(e)
        rows = [(label, price) for label, price, _ in worked["rows"]]
        if worked["gst_amount"] > 0:
            rows.append(
                (f"GST @ {float(worked['gst_percent']):g}%", worked["gst_amount"])
            )
        data = QuotationIn(
            customer_id=e.customer_id,
            party_name=e.party_name,
            party_phone=e.party_phone,
            party_address=e.party_address,
            subject=f"Quotation for {e.title}",
            lines=[
                QuotationLine(description=label[:300], unit_price=price)
                for label, price in rows
            ],
            valid_days=e.valid_days,
            notes=e.notes,
            terms=DEMOLITION_TERMS.get(worked["direction"]),
        )
        old = db.get(Letter, e.letter_id) if e.letter_id else None
        if old and old.status != "issued":
            old = None
        letter = letter_service.issue_quotation(db, user, data, existing=old)
        e.letter_id = letter.id
        return _saved(uow, e)


def _win_building(db: Session, user: User, e: Estimate, body: AcceptIn) -> None:
    """Make the demolition building, or mark the one being quoted for as won."""
    worked = estimate_service.figures(e)
    access = iam.Access(db, user, "demolition:building:write")
    if e.building_id:
        building = demolition_service.get(db, e.building_id, lock=True)
        access.check(building.place_id)
        if building.status != "quoting":
            raise HTTPException(409, "That building is already past quoting")
    else:
        if not (body.place_id and body.client_kind):
            raise HTTPException(
                422, "Say which place manages it, and government or private"
            )
        if not db.get(PlantUnit, body.place_id):
            raise HTTPException(422, "That place does not exist")
        access.check(body.place_id)
        building = DemoBuilding(
            code=demolition_service.next_code(db),
            name=e.title[:120],
            client_kind=body.client_kind,
            client_name=e.party_name,
            contact=e.party_phone,
            address=e.party_address,
            place_id=body.place_id,
            created_by=user.id,
        )
        db.add(building)
    building.direction = worked["direction"]
    building.agreed_amount = worked["total"]
    building.status = "won"
    db.flush()
    e.building_id = building.id


@router.post("/{estimate_id}/accept", response_model=EstimateOut)
def accept_estimate(
    estimate_id: UUID,
    body: AcceptIn,
    user: User = Depends(require(WRITE)),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The customer said yes. Furniture and carving become a draft order, demolition a
    won building; timber is billed at the counter as usual."""
    with uow:
        db = uow.session
        e = estimate_service.lock(db, estimate_id)
        estimate_service.require_open(e)
        if e.kind == "demolition":
            _win_building(db, user, e, body)
        elif e.kind != "timber":
            if not iam.allowed(db, user, "sales:order:create"):
                raise HTTPException(403, "Missing permission: sales:order:create")
            order = estimate_service.make_order(uow, e, user.id, body.expected_delivery)
            e.order_id = order.id
        e.status = "accepted"
        return _saved(uow, e)


class ConvertIn(BaseModel):
    expected_delivery: Optional[date] = None


@router.post("/{estimate_id}/convert", response_model=EstimateOut, status_code=201)
def convert_estimate_to_order(
    estimate_id: UUID,
    body: Optional[ConvertIn] = None,
    user: User = Depends(require(WRITE)),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """1-click conversion of an open furniture/carving estimate into a draft order."""
    with uow:
        db = uow.session
        e = estimate_service.lock(db, estimate_id)
        estimate_service.require_open(e)
        if e.kind == "demolition":
            raise HTTPException(
                status_code=400,
                detail="Demolition estimates must be accepted via /accept with a place_id",
            )
        if e.kind == "timber":
            raise HTTPException(
                status_code=400,
                detail="Timber estimates are billed directly at the counter",
            )
        if not iam.allowed(db, user, "sales:order:create"):
            raise HTTPException(403, "Missing permission: sales:order:create")
        order = estimate_service.make_order(
            uow, e, user.id, body.expected_delivery if body else None
        )
        e.order_id = order.id
        e.status = "accepted"
        return _saved(uow, e)
