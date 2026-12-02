"""Demolition contracts: what a building cost, what it gave, and where that leaves us.

Costs and the contract price are also expenses, so profit and the accounts follow. A deposit is
money that should come back, so it is neither a cost nor income. Money received (a fee for
clearing, or what was recovered and sold) is recorded here; putting those sales on the counter
bill comes later. Tax on a sale is whatever the accountant says and is kept with the sale.
"""

from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.models.demolition import (
    DemoBuilding,
    DemoCost,
    DemoDue,
    DemoPayment,
    DemoPhoto,
    DemoRecovered,
)
from app.models.expense import Expense
from app.models.labour import CasualDay
from app.services import audit, demo_sale_service
from app.services.labour_service import today

ZERO = Decimal("0.00")


def next_code(db: Session) -> str:
    n = db.execute(text("select nextval('demo_building_seq')")).scalar_one()
    return f"DM-{n:04d}"


def get(db: Session, building_id, lock: bool = False) -> DemoBuilding:
    q = db.query(DemoBuilding).filter(DemoBuilding.id == building_id)
    b = (q.with_for_update() if lock else q).first()
    if not b:
        raise HTTPException(status_code=404, detail="Building not found")
    return b


def _not_future(day: date) -> None:
    if day > today():
        raise HTTPException(status_code=422, detail="That day has not come yet")


def _expense(db, building, day, category, amount, payee, method, note, user_id):
    e = Expense(
        spent_on=day,
        category=category,
        amount=amount,
        payee=payee,
        method=method,
        notes=f"{building.code} {building.name}" + (f": {note}" if note else ""),
        created_by=user_id,
    )
    db.add(e)
    db.flush()
    return e


def pay(db: Session, building: DemoBuilding, data, user_id) -> DemoPayment:
    """The price or fee, a deposit, or a deposit coming back. Only money we pay as the price
    is an expense."""
    _not_future(data.paid_on)
    if data.purpose == "deposit_refund":
        held = deposit_held(db, building.id)
        if data.amount > held:
            raise HTTPException(
                status_code=422, detail=f"Only {held} is held as deposit"
            )
    expense = None
    if data.purpose == "price" and building.direction == "we_pay":
        expense = _expense(
            db,
            building,
            data.paid_on,
            "Demolition Contract",
            data.amount,
            building.client_name,
            data.method,
            data.reference,
            user_id,
        )
    row = DemoPayment(
        building_id=building.id,
        expense_id=expense.id if expense else None,
        created_by=user_id,
        **data.model_dump(),
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        user_id,
        "demo_payments",
        row.id,
        "pay",
        new={"building": building.code, "amount": data.amount, "purpose": data.purpose},
    )
    db.commit()
    db.refresh(row)
    return row


def spend(db: Session, building: DemoBuilding, data, user_id) -> DemoCost:
    _not_future(data.spent_on)
    expense = _expense(
        db,
        building,
        data.spent_on,
        "Demolition",
        data.amount,
        data.payee,
        data.method,
        data.note or data.kind,
        user_id,
    )
    row = DemoCost(
        building_id=building.id,
        expense_id=expense.id,
        created_by=user_id,
        **data.model_dump(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def void(db: Session, model, row_id, reason: str, user_id):
    """Take back a wrong payment or cost: it stays on record, and its expense is voided."""
    row = db.query(model).filter(model.id == row_id).with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail="Entry not found")
    if row.voided_at is not None:
        raise HTTPException(status_code=409, detail="This entry is already undone")
    now = datetime.now(timezone.utc)
    row.voided_at, row.voided_by, row.void_reason = now, user_id, reason
    if row.expense_id:
        e = db.get(Expense, row.expense_id)
        if e and e.voided_at is None:
            e.voided_at, e.voided_by, e.void_reason = now, user_id, reason
    audit.record(
        db, user_id, model.__tablename__, row.id, "void", new={"reason": reason}
    )
    db.commit()
    db.refresh(row)
    return row


def _live(db: Session, model, building_id) -> list:
    return (
        db.query(model)
        .filter(model.building_id == building_id)
        .order_by(model.created_at)
        .all()
    )


def deposit_held(db: Session, building_id) -> Decimal:
    rows = [p for p in _live(db, DemoPayment, building_id) if p.voided_at is None]
    out = sum((p.amount for p in rows if p.purpose == "deposit"), ZERO)
    back = sum((p.amount for p in rows if p.purpose == "deposit_refund"), ZERO)
    return out - back


def statement(db: Session, building: DemoBuilding) -> dict:
    payments = _live(db, DemoPayment, building.id)
    costs = _live(db, DemoCost, building.id)
    dues = (
        db.query(DemoDue)
        .filter(DemoDue.building_id == building.id)
        .order_by(DemoDue.due_date)
        .all()
    )
    found = _live(db, DemoRecovered, building.id)
    price = [p for p in payments if p.purpose == "price" and p.voided_at is None]
    paid = sum((p.amount for p in price), ZERO)
    days, labour = (
        db.query(
            func.coalesce(func.sum(CasualDay.portion), 0),
            func.coalesce(func.sum(CasualDay.amount), 0),
        )
        .filter(CasualDay.building_id == building.id)
        .one()
    )
    by_kind: dict = {}
    for c in costs:
        if c.voided_at is None:
            by_kind[c.kind] = by_kind.get(c.kind, ZERO) + c.amount
    spent = sum(by_kind.values(), ZERO) + Decimal(labour)
    sold = sum((r.sold_amount or ZERO for r in found if r.state == "sold"), ZERO)
    tax = sum((r.sold_tax or ZERO for r in found if r.state == "sold"), ZERO)
    yard = sum(
        (r.estimated_value for r in found if r.state in ("at_site", "in_yard")), ZERO
    )
    from_depot, depot_unsold = demo_sale_service.sold_from_depot(db, found)
    sold += from_depot
    yard += depot_unsold
    got: dict = {}
    for r in found:
        if r.state != "written_off":
            key = (r.kind, r.wood or "", r.unit)
            got[key] = got.get(key, Decimal(0)) + r.quantity
    we_pay = building.direction == "we_pay"
    cash = sold - spent + (-paid if we_pay else paid)
    return {
        "money": {
            "direction": building.direction,
            "agreed": building.agreed_amount,
            "paid": paid,
            "payments": len(price),
            "balance": building.agreed_amount - paid,
            "deposit_held": deposit_held(db, building.id),
        },
        "spent": {
            "by_kind": by_kind,
            "labour_days": days,
            "labour": labour,
            "total": spent,
        },
        "got": [
            {"kind": k, "wood": w or None, "unit": u, "quantity": q}
            for (k, w, u), q in sorted(got.items())
        ],
        "sold": sold,
        "sold_tax": tax,
        "yard_estimate": yard,
        "cash_result": cash,
        "result_with_yard": cash + yard,
        "dues": dues,
        "payments": payments,
        "costs": costs,
        "recovered": found,
        "photos": _live(db, DemoPhoto, building.id),
    }
