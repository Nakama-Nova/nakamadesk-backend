"""Partners in one building: a fixed share of its profit or loss each, and the money they
put in and take out. All money passes through us, so the building's own costs and sales
stay as they are; partner money is neither income nor cost (docs/DEMOLITION_PARTNERS.md).
"""

from datetime import date
from decimal import Decimal
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.demolition import MONEY, READ, Method, VoidIn, _mine
from app.db.deps import get_db
from app.iam.service import Access, require_place
from app.models.demolition import DemoPartner, DemoPartnerMoney
from app.services import audit
from app.services import demolition_service as svc
from app.services.labour_service import today

router = APIRouter(prefix="/demolition", tags=["Demolition partners"])
ZERO, PAISA = Decimal("0.00"), Decimal("0.01")


class PartnerIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    share_percent: Decimal = Field(gt=0, lt=100, max_digits=5, decimal_places=2)


class MoneyIn(BaseModel):
    paid_on: date
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    direction: Literal["in", "out"]
    method: Method = "cash"
    note: Optional[str] = Field(default=None, max_length=200)


class MoneyRow(MoneyIn):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    partner_id: UUID


class PartnerOut(PartnerIn):
    id: UUID
    put_in: Decimal
    taken_out: Decimal
    share: Decimal  # their part of the money result so far; below zero is a loss
    share_with_yard: Decimal  # counting what is still unsold at its estimate
    balance: Decimal  # put_in - taken_out + share: above zero we owe them


class PartnershipOut(BaseModel):
    result: Decimal
    result_with_yard: Decimal
    our_percent: Decimal
    our_share: Decimal
    our_share_with_yard: Decimal
    partners: List[PartnerOut]
    money: List[MoneyRow]


def _view(db: Session, building) -> dict:
    whole = svc.statement(db, building)
    result, with_yard = whole["cash_result"], whole["result_with_yard"]
    partners = (
        db.query(DemoPartner)
        .filter(DemoPartner.building_id == building.id)
        .order_by(DemoPartner.created_at)
        .all()
    )
    money = (
        db.query(DemoPartnerMoney)
        .filter(
            DemoPartnerMoney.building_id == building.id,
            DemoPartnerMoney.voided_at.is_(None),
        )
        .order_by(DemoPartnerMoney.paid_on, DemoPartnerMoney.created_at)
        .all()
    )

    def part(amount, percent):
        return (amount * percent / 100).quantize(PAISA)

    rows = []
    for p in partners:
        mine = [m for m in money if m.partner_id == p.id]
        put_in = sum((m.amount for m in mine if m.direction == "in"), ZERO)
        out = sum((m.amount for m in mine if m.direction == "out"), ZERO)
        share = part(result, p.share_percent)
        rows.append(
            {
                "id": p.id,
                "name": p.name,
                "share_percent": p.share_percent,
                "put_in": put_in,
                "taken_out": out,
                "share": share,
                "share_with_yard": part(with_yard, p.share_percent),
                "balance": put_in - out + share,
            }
        )
    return {
        "result": result,
        "result_with_yard": with_yard,
        "our_percent": 100 - sum((p.share_percent for p in partners), ZERO),
        # what is left after theirs, so the parts always add up to the paisa
        "our_share": result - sum((r["share"] for r in rows), ZERO),
        "our_share_with_yard": with_yard
        - sum((r["share_with_yard"] for r in rows), ZERO),
        "partners": rows,
        "money": [MoneyRow.model_validate(m) for m in money],
    }


def _partner(db: Session, acc: Access, partner_id) -> DemoPartner:
    row = db.get(DemoPartner, partner_id)
    if not row:
        raise HTTPException(status_code=404, detail="Partner not found")
    _mine(db, acc, row.building_id, lock=True)
    return row


def _room_for(db: Session, building_id, percent: Decimal, but_not=None) -> None:
    taken = sum(
        (
            p.share_percent
            for p in db.query(DemoPartner).filter(
                DemoPartner.building_id == building_id
            )
            if p.id != but_not
        ),
        ZERO,
    )
    if taken + percent >= 100:
        raise HTTPException(
            status_code=422,
            detail=f"Partners already have {taken}%; some share must stay yours",
        )


@router.get("/buildings/{building_id}/partners", response_model=PartnershipOut)
def partnership(
    building_id: UUID,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    return _view(db, _mine(db, acc, building_id))


@router.post(
    "/buildings/{building_id}/partners",
    response_model=PartnershipOut,
    status_code=201,
)
def add_partner(
    building_id: UUID,
    body: PartnerIn,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    building = _mine(db, acc, building_id, lock=True)
    _room_for(db, building.id, body.share_percent)
    row = DemoPartner(
        building_id=building.id, created_by=acc.user.id, **body.model_dump()
    )
    db.add(row)
    db.flush()
    audit.record(db, acc.user.id, "demo_partners", row.id, "add", new=body.model_dump())
    db.commit()
    return _view(db, building)


@router.put("/partners/{partner_id}", response_model=PartnershipOut)
def edit_partner(
    partner_id: UUID,
    body: PartnerIn,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    row = _partner(db, acc, partner_id)
    _room_for(db, row.building_id, body.share_percent, but_not=row.id)
    old = {"name": row.name, "share_percent": row.share_percent}
    row.name, row.share_percent = body.name, body.share_percent
    audit.record(
        db,
        acc.user.id,
        "demo_partners",
        row.id,
        "update",
        old=old,
        new=body.model_dump(),
    )
    db.commit()
    return _view(db, svc.get(db, row.building_id))


@router.delete("/partners/{partner_id}", status_code=204)
def remove_partner(
    partner_id: UUID,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    """Only a partner added by mistake: one with money on record stays."""
    row = _partner(db, acc, partner_id)
    if db.query(DemoPartnerMoney).filter(DemoPartnerMoney.partner_id == row.id).first():
        raise HTTPException(
            status_code=409, detail="Money is recorded for this partner"
        )
    audit.record(db, acc.user.id, "demo_partners", row.id, "delete")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.post(
    "/partners/{partner_id}/money", response_model=PartnershipOut, status_code=201
)
def partner_money(
    partner_id: UUID,
    body: MoneyIn,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    if body.paid_on > today():
        raise HTTPException(status_code=422, detail="That day has not come yet")
    partner = _partner(db, acc, partner_id)
    row = DemoPartnerMoney(
        building_id=partner.building_id,
        partner_id=partner.id,
        created_by=acc.user.id,
        **body.model_dump(),
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        acc.user.id,
        "demo_partner_money",
        row.id,
        body.direction,
        new={"partner": partner.name, "amount": body.amount},
    )
    db.commit()
    return _view(db, svc.get(db, partner.building_id))


@router.post("/partner-money/{money_id}/void", response_model=PartnershipOut)
def void_partner_money(
    money_id: UUID,
    body: VoidIn,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    row = db.get(DemoPartnerMoney, money_id)
    if not row:
        raise HTTPException(status_code=404, detail="Entry not found")
    building = _mine(db, acc, row.building_id)
    svc.void(db, DemoPartnerMoney, money_id, body.reason, acc.user.id)
    return _view(db, building)
