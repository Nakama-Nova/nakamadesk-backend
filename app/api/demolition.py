"""Demolition and salvage: one old building is one contract. Place-aware: a manager sees only
the buildings their place manages."""

from datetime import date
from decimal import Decimal
from typing import Dict, List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import Access, require_place
from app.models.demolition import (
    DemoBuilding,
    DemoCost,
    DemoDue,
    DemoPayment,
    DemoRecovered,
)
from app.models.plant_unit import PlantUnit
from app.services import demolition_service as svc

router = APIRouter(prefix="/demolition", tags=["Demolition"])

READ, WRITE, MONEY = (
    "demolition:building:read",
    "demolition:building:write",
    "demolition:money:write",
)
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
    state: Literal["at_site", "in_yard", "sold", "used", "written_off"] = "at_site"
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
    acc: Access = Depends(require_place(READ)), db: Session = Depends(get_db)
):
    q = acc.narrow(db.query(DemoBuilding), DemoBuilding.place_id)
    return q.order_by(DemoBuilding.created_at.desc()).all()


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
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    return _save(db, row)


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
    }
    for key, model in rows.items():
        out[key] = [model.model_validate(r) for r in out[key]]
    return {"building": BuildingOut.model_validate(b), **out}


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
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    return _save(db, row)
