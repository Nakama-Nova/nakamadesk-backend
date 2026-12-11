"""Partners in one building: each shares its profit or loss by a fixed percentage or by the
money put in, or only lends and gets it back. The money they put in and take out. All money passes through us, so the building's own costs and sales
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
from app.models.demolition import DemoBuilding, DemoPartner, DemoPartnerMoney
from app.services import audit
from app.services import demolition_service as svc
from app.services.labour_service import today

router = APIRouter(prefix="/demolition", tags=["Demolition partners"])
ZERO, PAISA = Decimal("0.00"), Decimal("0.01")


Kind = Literal["percent", "invested", "debt"]


class PartnerIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    # left out: a new partner is 'percent', an edited one stays as they are
    kind: Optional[Kind] = None
    share_percent: Optional[Decimal] = Field(
        default=None, gt=0, lt=100, max_digits=5, decimal_places=2
    )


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


class PartnerOut(BaseModel):
    id: UUID
    name: str
    kind: Kind
    share_percent: Decimal  # what it works out to; 0 for a debt
    put_in: Decimal
    taken_out: Decimal
    share: Decimal  # their part of the money result so far; below zero is a loss
    share_with_yard: Decimal  # counting what is still unsold at its estimate
    balance: Decimal  # put_in - taken_out + share: above zero we owe them


class PartnershipOut(BaseModel):
    basis: Literal["percent", "invested"]
    our_invested: Decimal
    our_money_missing: bool  # shared by money put in, but ours is not recorded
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

    def total(partner_id, direction):
        return sum(
            (
                m.amount
                for m in money
                if m.partner_id == partner_id and m.direction == direction
            ),
            ZERO,
        )

    ours = next((p for p in partners if p.kind == "ours"), None)
    others = [p for p in partners if p.kind != "ours"]
    basis = "invested" if any(p.kind == "invested" for p in others) else "percent"
    our_invested = total(ours.id, "in") if ours else ZERO
    pool = our_invested + sum(
        (total(p.id, "in") for p in others if p.kind == "invested"), ZERO
    )

    def fraction(p) -> Decimal:
        if p.kind == "percent":
            return p.share_percent / 100
        if p.kind == "invested" and pool:
            return total(p.id, "in") / pool
        return ZERO

    rows = []
    for p in others:
        put_in, out = total(p.id, "in"), total(p.id, "out")
        part = fraction(p)
        share = (result * part).quantize(PAISA)
        rows.append(
            {
                "id": p.id,
                "name": p.name,
                "kind": p.kind,
                "share_percent": (part * 100).quantize(PAISA),
                "put_in": put_in,
                "taken_out": out,
                "share": share,
                "share_with_yard": (with_yard * part).quantize(PAISA),
                "balance": put_in - out + share,
            }
        )
    return {
        "basis": basis,
        "our_invested": our_invested,
        "our_money_missing": basis == "invested" and not our_invested,
        "result": result,
        "result_with_yard": with_yard,
        "our_percent": 100 - sum((r["share_percent"] for r in rows), ZERO),
        # what is left after theirs, so the parts always add up to the paisa
        "our_share": result - sum((r["share"] for r in rows), ZERO),
        "our_share_with_yard": with_yard
        - sum((r["share_with_yard"] for r in rows), ZERO),
        "partners": rows,
        "money": [MoneyRow.model_validate(m) for m in money],
    }


def share_of_partners(db: Session) -> Decimal:
    """What the partners' shares come to over every building, as of now; below zero
    when they are carrying part of a loss."""
    shared = db.query(DemoPartner.building_id).filter(
        DemoPartner.kind.in_(("percent", "invested"))
    )
    return sum(
        (
            row["share"]
            for b in db.query(DemoBuilding).filter(DemoBuilding.id.in_(shared))
            for row in _view(db, b)["partners"]
        ),
        ZERO,
    )


def _partner(db: Session, acc: Access, partner_id) -> DemoPartner:
    row = db.get(DemoPartner, partner_id)
    if not row or row.kind == "ours":
        raise HTTPException(status_code=404, detail="Partner not found")
    _mine(db, acc, row.building_id, lock=True)
    return row


def _terms(
    db: Session, building_id, kind: str, percent: Optional[Decimal], but_not=None
) -> Optional[Decimal]:
    """The percentage to store, after checking these terms fit the other partners'."""
    others = [
        p
        for p in db.query(DemoPartner).filter(DemoPartner.building_id == building_id)
        if p.id != but_not
    ]
    clash = {"percent": "invested", "invested": "percent"}.get(kind)
    if clash and any(p.kind == clash for p in others):
        raise HTTPException(
            status_code=422,
            detail="One building is shared either by fixed percentage or by money "
            "put in, not both",
        )
    if kind != "percent":
        return None
    if percent is None:
        raise HTTPException(status_code=422, detail="Enter their share in percent")
    taken = sum((p.share_percent for p in others if p.kind == "percent"), ZERO)
    if taken + percent >= 100:
        raise HTTPException(
            status_code=422,
            detail=f"Partners already have {taken}%; some share must stay yours",
        )
    return percent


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
    kind = body.kind or "percent"
    row = DemoPartner(
        building_id=building.id,
        created_by=acc.user.id,
        name=body.name,
        kind=kind,
        share_percent=_terms(db, building.id, kind, body.share_percent),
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
    kind = body.kind or row.kind
    percent = _terms(db, row.building_id, kind, body.share_percent, but_not=row.id)
    old = {"name": row.name, "kind": row.kind, "share_percent": row.share_percent}
    row.name, row.kind, row.share_percent = body.name, kind, percent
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
    return _record(db, acc, _partner(db, acc, partner_id), body)


@router.post(
    "/buildings/{building_id}/our-money",
    response_model=PartnershipOut,
    status_code=201,
)
def our_money(
    building_id: UUID,
    body: MoneyIn,
    acc: Access = Depends(require_place(MONEY)),
    db: Session = Depends(get_db),
):
    """What we put into the building ourselves, for sharing by money put in."""
    building = _mine(db, acc, building_id, lock=True)
    ours = (
        db.query(DemoPartner)
        .filter(DemoPartner.building_id == building.id, DemoPartner.kind == "ours")
        .first()
    )
    if not ours:
        ours = DemoPartner(
            building_id=building.id, name="Us", kind="ours", created_by=acc.user.id
        )
        db.add(ours)
        db.flush()
    return _record(db, acc, ours, body)


def _record(db: Session, acc: Access, partner: DemoPartner, body: MoneyIn) -> dict:
    if body.paid_on > today():
        raise HTTPException(status_code=422, detail="That day has not come yet")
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
