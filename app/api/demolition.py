"""Demolition and salvage: one old building is one contract. Place-aware: a manager sees only
the buildings their place manages."""

from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import Access, require_place
from app.models.demolition import (
    DemoAgreement,
    DemoBuilding,
    DemoCost,
    DemoDue,
    DemoPartner,
    DemoPayment,
    DemoPhoto,
    DemoRecovered,
)
from app.models.labour import CasualDay
from app.models.plant_unit import PlantUnit
from app.services import (
    demo_agreement_service,
    demo_sale_service,
    demo_statement_pdf,
    letter_service,
    media_service,
    report_pdf,
)
from app.services import demo_photo_service as photos_svc
from app.services import demolition_service as svc
from app.services.labour_service import today
from app.services.object_store import S3Store, get_store_or_none
from app.utils.paging import Page

router = APIRouter(prefix="/demolition", tags=["Demolition"])

READ, WRITE, MONEY = (
    "demolition:building:read",
    "demolition:building:write",
    "demolition:money:write",
)
DELETE = "demolition:building:delete"
Method = Literal["cash", "upi", "bank", "cheque"]
KINDS = Literal[
    "simhadwaram",
    "door",
    "window",
    "beam",
    "log",
    "plank",
    "carved",
    "iron",
    "wood_scrap",
    "brick",
    "other",
]
WOODS = Literal["burma_teak", "balharshah_teak", "country_teak", "other"]
UNITS = Literal["pc", "cft", "kg", "ton", "load"]


def _amount(**kw):
    return Field(max_digits=14, decimal_places=2, **kw)


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class BuildingIn(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    client_kind: Literal["government", "private"]
    client_name: Optional[str] = Field(default=None, max_length=120)
    contact: Optional[str] = Field(default=None, max_length=60)
    address: Optional[str] = Field(default=None, max_length=300)
    order_no: Optional[str] = Field(default=None, max_length=80)
    agreement_date: Optional[date] = None
    deadline: Optional[date] = None
    direction: Literal["we_pay", "they_pay"]
    agreed_amount: Decimal = _amount(default=Decimal(0), ge=0)
    status: Literal["quoting", "won", "working", "cleared", "closed"] = "won"
    place_id: UUID
    tax_note: Optional[str] = Field(default=None, max_length=200)
    about: Optional[str] = Field(default=None, max_length=2000)
    latitude: Optional[Decimal] = Field(
        default=None, ge=-90, le=90, max_digits=9, decimal_places=6
    )
    longitude: Optional[Decimal] = Field(
        default=None, ge=-180, le=180, max_digits=9, decimal_places=6
    )
    notes: Optional[str] = Field(default=None, max_length=500)


class BuildingOut(BuildingIn, Out):
    id: UUID
    code: str


class DueIn(BaseModel):
    due_date: date
    amount: Decimal = _amount(gt=0)
    note: Optional[str] = Field(default=None, max_length=200)


class DueOut(DueIn, Out):
    id: UUID


class PaymentIn(BaseModel):
    paid_on: date
    amount: Decimal = _amount(gt=0)
    purpose: Literal["price", "deposit", "deposit_refund"] = "price"
    method: Method = "cash"
    reference: Optional[str] = Field(default=None, max_length=100)


class PaymentOut(PaymentIn, Out):
    id: UUID
    voided_at: Optional[object] = None
    void_reason: Optional[str] = None


class CostIn(BaseModel):
    spent_on: date
    kind: Literal["load", "machine", "permit", "fuel", "food", "other"]
    amount: Decimal = _amount(gt=0)
    payee: Optional[str] = Field(default=None, max_length=100)
    method: Method = "cash"
    vehicle_no: Optional[str] = Field(default=None, max_length=30)
    trips: Optional[int] = Field(default=None, ge=1, le=1000)
    note: Optional[str] = Field(default=None, max_length=200)


class CostOut(CostIn, Out):
    id: UUID
    voided_at: Optional[object] = None
    void_reason: Optional[str] = None


class RecoveredIn(BaseModel):
    kind: KINDS
    wood: Optional[WOODS] = None
    description: Optional[str] = Field(default=None, max_length=200)
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=3)
    unit: UNITS = "pc"
    estimated_value: Decimal = _amount(default=Decimal(0), ge=0)
    state: Literal["at_site", "in_yard", "in_depot", "sold", "used", "written_off"] = (
        "at_site"
    )
    sold_on: Optional[date] = None
    sold_amount: Optional[Decimal] = _amount(default=None, ge=0)
    sold_tax: Optional[Decimal] = _amount(default=None, ge=0)
    buyer: Optional[str] = Field(default=None, max_length=120)
    sale_reference: Optional[str] = Field(default=None, max_length=60)
    sale_basis: Optional[Literal["weight", "load", "piece"]] = None
    weight_kg: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=12, decimal_places=3
    )
    weigh_slip: Optional[str] = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def a_sale_is_complete(self):
        if self.state == "sold":
            if self.sold_amount is None or not self.sold_on or not self.sale_reference:
                raise ValueError(
                    "a sale needs its date, amount and bill or receipt number"
                )
            if self.sale_basis == "weight" and not self.weight_kg:
                raise ValueError("a sale by weight needs the weighbridge weight")
        else:
            self.sold_on = self.sold_amount = self.sold_tax = None
            self.buyer = self.sale_reference = None
            self.sale_basis = self.weight_kg = self.weigh_slip = None
        return self


class RecoveredOut(RecoveredIn, Out):
    id: UUID
    timber_lot_id: Optional[UUID] = None


class VoidIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


class MoneyOut(BaseModel):
    direction: str
    agreed: Decimal
    paid: Decimal
    payments: int
    balance: Decimal
    deposit_held: Decimal


class SpentOut(BaseModel):
    by_kind: Dict[str, Decimal]
    labour_days: Decimal
    labour: Decimal
    total: Decimal


class GotOut(BaseModel):
    kind: str
    wood: Optional[str] = None
    unit: str
    quantity: Decimal


class PhotoOut(Out):
    id: UUID
    building_id: UUID
    stage: str
    caption: Optional[str] = None
    taken_at: Optional[datetime] = None
    latitude: Optional[Decimal] = None
    longitude: Optional[Decimal] = None
    place_from: Optional[str] = None
    created_at: datetime


class StatementOut(BaseModel):
    building: BuildingOut
    money: MoneyOut
    spent: SpentOut
    got: List[GotOut]
    sold: Decimal
    sold_tax: Decimal
    yard_estimate: Decimal
    cash_result: Decimal
    result_with_yard: Decimal
    dues: List[DueOut]
    payments: List[PaymentOut]
    costs: List[CostOut]
    recovered: List[RecoveredOut]
    photos: List[PhotoOut] = []


def _mine(db: Session, acc: Access, building_id, lock: bool = False) -> DemoBuilding:
    b = svc.get(db, building_id, lock)
    acc.check(b.place_id)
    return b


def _place(db: Session, place_id) -> None:
    if not db.get(PlantUnit, place_id):
        raise HTTPException(status_code=404, detail="Place not found")


def _save(db: Session, row):
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("/buildings", response_model=List[BuildingOut])
def buildings(
    page: Page = Depends(),
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    q = acc.narrow(db.query(DemoBuilding), DemoBuilding.place_id)
    q = q.order_by(DemoBuilding.created_at.desc(), DemoBuilding.id)
    return page.apply(q).all()


@router.post("/buildings", response_model=BuildingOut, status_code=201)
def add_building(
    body: BuildingIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    acc.check(body.place_id)
    _place(db, body.place_id)
    row = DemoBuilding(
        code=svc.next_code(db), created_by=acc.user.id, **body.model_dump()
    )
    return _save(db, row)


@router.put("/buildings/{building_id}", response_model=BuildingOut)
def edit_building(
    building_id: UUID,
    body: BuildingIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    row = _mine(db, acc, building_id, lock=True)
    acc.check(body.place_id)
    _place(db, body.place_id)
    if body.direction != row.direction and svc.statement(db, row)["payments"]:
        raise HTTPException(
            status_code=409,
            detail="Who pays cannot change once payments are recorded",
        )
    data = body.model_dump()
    for key in ("about", "latitude", "longitude"):  # an older app leaves them alone
        if key not in body.model_fields_set:
            data.pop(key)
    for k, v in data.items():
        setattr(row, k, v)
    return _save(db, row)


@router.delete("/buildings/{building_id}", status_code=204)
def delete_building(
    building_id: UUID,
    acc: Access = Depends(require_place(DELETE)),
    db: Session = Depends(get_db),
):
    """Remove a building entered by mistake: only while nothing at all is recorded on it."""
    row = _mine(db, acc, building_id, lock=True)
    used = (
        DemoDue,
        DemoPayment,
        DemoCost,
        DemoRecovered,
        DemoPhoto,
        CasualDay,
        DemoPartner,
    )
    used += (DemoAgreement,)
    if any(db.query(m.id).filter(m.building_id == row.id).first() for m in used):
        raise HTTPException(
            status_code=409,
            detail="Things are recorded on this building: mark it closed instead",
        )
    db.delete(row)
    db.commit()


@router.get("/buildings/{building_id}/statement", response_model=StatementOut)
def statement(
    building_id: UUID,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    b = _mine(db, acc, building_id)
    out = svc.statement(db, b)
    rows = {
        "dues": DueOut,
        "payments": PaymentOut,
        "costs": CostOut,
        "recovered": RecoveredOut,
        "photos": PhotoOut,
    }
    for key, model in rows.items():
        out[key] = [model.model_validate(r) for r in out[key]]
    return {"building": BuildingOut.model_validate(b), **out}


def _pdf(content: bytes, name: str) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/buildings/{building_id}/statement.pdf")
def statement_pdf(
    building_id: UUID,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """The statement to print, ending with the signature lines (and the caller's own picture)."""
    b = _mine(db, acc, building_id)
    who, picture = demo_agreement_service.printer(db, acc.user, store)
    pdf = demo_statement_pdf.statement(
        b, svc.statement(db, b), letter_service.get_profile(db), who, picture, today()
    )
    return _pdf(pdf, f"{b.code}-statement.pdf")


@router.get("/buildings.pdf")
def buildings_pdf(
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """Every building I may see on one page: agreed, paid, balance and cash result."""
    q = acc.narrow(db.query(DemoBuilding), DemoBuilding.place_id)
    rows = q.order_by(DemoBuilding.code).limit(report_pdf.MAX_ROWS).all()
    who, picture = demo_agreement_service.printer(db, acc.user, store)
    pdf = demo_statement_pdf.buildings(
        [(b, svc.statement(db, b)) for b in rows],
        letter_service.get_profile(db),
        who,
        picture,
        today(),
    )
    return _pdf(pdf, "demolition-buildings.pdf")


@router.get("/for-sale.pdf")
def for_sale_pdf(
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """The recovered items not yet sold, to print for the yard or the counter."""
    rows = demo_sale_service.for_sale(
        db, None, scope=lambda x: acc.narrow(x, DemoBuilding.place_id)
    )[: report_pdf.MAX_ROWS]
    who, picture = demo_agreement_service.printer(db, acc.user, store)
    pdf = demo_statement_pdf.for_sale(
        rows, letter_service.get_profile(db), who, picture, today()
    )
    return _pdf(pdf, "demolition-unsold.pdf")


@router.post("/buildings/{building_id}/dues", response_model=DueOut, status_code=201)
def add_due(
    building_id: UUID,
    body: DueIn,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    b = _mine(db, acc, building_id)
    return _save(db, DemoDue(building_id=b.id, **body.model_dump()))


@router.delete("/dues/{due_id}", status_code=204)
def remove_due(
    due_id: UUID,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    row = db.get(DemoDue, due_id)
    if not row:
        raise HTTPException(status_code=404, detail="Instalment not found")
    _mine(db, acc, row.building_id)
    db.delete(row)
    db.commit()


@router.post(
    "/buildings/{building_id}/payments", response_model=PaymentOut, status_code=201
)
def add_payment(
    building_id: UUID,
    body: PaymentIn,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    return svc.pay(db, _mine(db, acc, building_id, lock=True), body, acc.user.id)


@router.post("/buildings/{building_id}/costs", response_model=CostOut, status_code=201)
def add_cost(
    building_id: UUID,
    body: CostIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    return svc.spend(db, _mine(db, acc, building_id), body, acc.user.id)


def _void(db, acc, model, row_id, reason):
    row = db.get(model, row_id)
    if row:
        _mine(db, acc, row.building_id)
    return svc.void(db, model, row_id, reason, acc.user.id)


@router.post("/payments/{payment_id}/void", response_model=PaymentOut)
def void_payment(
    payment_id: UUID,
    body: VoidIn,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    return _void(db, acc, DemoPayment, payment_id, body.reason)


@router.post("/costs/{cost_id}/void", response_model=CostOut)
def void_cost(
    cost_id: UUID,
    body: VoidIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    return _void(db, acc, DemoCost, cost_id, body.reason)


@router.post(
    "/buildings/{building_id}/recovered", response_model=RecoveredOut, status_code=201
)
def add_recovered(
    building_id: UUID,
    body: RecoveredIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    b = _mine(db, acc, building_id)
    if body.state == "in_depot":
        raise HTTPException(
            status_code=409, detail="Add it first, then move it to the timber depot"
        )
    return _save(
        db,
        DemoRecovered(building_id=b.id, created_by=acc.user.id, **body.model_dump()),
    )


@router.put("/recovered/{item_id}", response_model=RecoveredOut)
def edit_recovered(
    item_id: UUID,
    body: RecoveredIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    row = db.get(DemoRecovered, item_id)
    if not row:
        raise HTTPException(status_code=404, detail="Item not found")
    _mine(db, acc, row.building_id)
    if row.state_before is not None:
        raise HTTPException(
            status_code=409,
            detail=f"This was sold on bill {row.sale_reference}: delete that bill to change it",
        )
    if (body.state == "in_depot") != (row.state == "in_depot"):
        raise HTTPException(
            status_code=409, detail="Use Move to timber depot to put something there"
        )
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    return _save(db, row)


@router.post(
    "/buildings/{building_id}/photos", response_model=PhotoOut, status_code=201
)
def add_photo(  # not async: reading the stamp takes a moment
    building_id: UUID,
    file: UploadFile = File(...),
    stage: str = Form("during"),
    caption: Optional[str] = Form(None),
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """A picture of the site (JPG, PNG or WebP, 10 MB). Its place and time are read from
    the file when it has them."""
    b = _mine(db, acc, building_id)
    data = file.file.read(media_service.max_read_size())
    return photos_svc.add(
        db, b, data, file.content_type or "", stage, caption, acc.user.id, store
    )


def _photo(db: Session, acc: Access, photo_id: UUID) -> DemoPhoto:
    row = db.get(DemoPhoto, photo_id)
    if not row:
        raise HTTPException(status_code=404, detail="Picture not found")
    _mine(db, acc, row.building_id)
    return row


@router.get("/photos/{photo_id}/image")
def photo_image(
    photo_id: UUID,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    row = _photo(db, acc, photo_id)
    return Response(
        content=photos_svc.read(row, store),
        media_type=row.content_type,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


class PlaceIn(BaseModel):
    text: str = Field(min_length=5, max_length=200)


@router.put("/photos/{photo_id}/place", response_model=PhotoOut)
def set_photo_place(
    photo_id: UUID,
    body: PlaceIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    """Type or paste the place printed on the picture, or correct what was read."""
    return photos_svc.set_place(db, _photo(db, acc, photo_id), body.text)


@router.delete("/photos/{photo_id}", status_code=204)
def delete_photo(
    photo_id: UUID,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    photos_svc.remove(db, _photo(db, acc, photo_id), store)


class ToTimberIn(BaseModel):
    species_id: UUID
    grade_id: Optional[UUID] = None
    form: Literal["log", "sawn"]
    length_ft: Decimal = Field(gt=0, max_digits=8, decimal_places=2)
    width_in: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=8, decimal_places=2
    )
    thickness_in: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=8, decimal_places=2
    )
    girth_in: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=8, decimal_places=2
    )
    pieces: int = Field(gt=0, le=100000)
    place_id: UUID
    bay: Optional[str] = Field(default=None, max_length=60)


class LotMadeOut(Out):
    id: UUID
    lot_code: str
    pieces: int
    cft: Decimal


@router.post(
    "/recovered/{item_id}/to-timber", response_model=LotMadeOut, status_code=201
)
def move_to_timber(
    item_id: UUID,
    body: ToTimberIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    """Receive a recovered log or timber into the depot, to be sold like any timber."""
    item = demo_sale_service.get_item(db, item_id, lock=True)
    _mine(db, acc, item.building_id)
    acc.check(body.place_id)
    _place(db, body.place_id)
    return demo_sale_service.to_timber(db, item, body, acc.user.id)


@router.get("/for-sale")
def recovered_for_sale(
    q: Optional[str] = None,
    page: Page = Depends(),
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    """Unsold recovered items, for putting on a counter bill."""
    mine = demo_sale_service.for_sale(
        db, q, scope=lambda x: acc.narrow(x, DemoBuilding.place_id)
    )
    return page.cut(mine)
