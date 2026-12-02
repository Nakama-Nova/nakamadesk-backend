"""Coolies (casual daily labour): mark who came, see what is owed, pay it.

A payment is also an expense ("Casual Labour"), so profit and the accounts follow. Cash paid
while the place's till is open is taken out of that till, so the drawer still adds up.
Whether PF or ESI apply to this labour is a question for the accountant; nothing here decides it.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.demolition import DemoBuilding
from app.models.expense import Expense
from app.models.labour import CasualDay, CasualPayment, CasualWorker
from app.models.till import CashMovement
from app.services import audit, pos_service

IST = timezone(timedelta(hours=5, minutes=30))
CATEGORY = "Casual Labour"


def today() -> date:
    return datetime.now(IST).date()


def money(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def get_worker(db: Session, worker_id, lock: bool = False) -> CasualWorker:
    q = db.query(CasualWorker).filter(CasualWorker.id == worker_id)
    w = (q.with_for_update() if lock else q).first()
    if not w:
        raise HTTPException(status_code=404, detail="Worker not found")
    return w


def mark(db: Session, worker: CasualWorker, data, user_id):
    """Set (or with portion 0 remove) a worker's day at a place. A paid day is fixed."""
    if data.work_date > today():
        raise HTTPException(status_code=422, detail="That day has not come yet")
    if not worker.is_active:
        raise HTTPException(status_code=409, detail=f"{worker.name} is switched off")
    row = (
        db.query(CasualDay)
        .filter_by(
            worker_id=worker.id, work_date=data.work_date, place_id=data.place_id
        )
        .first()
    )
    if row is not None and row.payment_id is not None:
        raise HTTPException(
            status_code=409,
            detail="That day is already paid: undo the payment to change it",
        )
    if data.portion == 0:
        if row is not None:
            db.delete(row)
            db.commit()
        return None
    elsewhere = (
        db.query(func.coalesce(func.sum(CasualDay.portion), 0))
        .filter(
            CasualDay.worker_id == worker.id,
            CasualDay.work_date == data.work_date,
            CasualDay.place_id != data.place_id,
        )
        .scalar()
    )
    if Decimal(str(elsewhere)) + data.portion > 2:
        raise HTTPException(
            status_code=422,
            detail=f"{worker.name} is already marked {elsewhere} day(s) elsewhere that day",
        )
    if row is None:
        row = CasualDay(
            worker_id=worker.id, work_date=data.work_date, place_id=data.place_id
        )
        db.add(row)
    row.portion = data.portion
    row.rate = money(data.rate if data.rate is not None else worker.day_rate)
    row.extra = money(data.extra)
    row.amount = money(row.rate * data.portion + row.extra)
    row.note, row.marked_by = data.note, user_id
    if "building_id" in data.model_fields_set:  # left out: it stays where it was
        if data.building_id and not db.get(DemoBuilding, data.building_id):
            raise HTTPException(status_code=404, detail="Building not found")
        row.building_id = data.building_id
    db.commit()
    db.refresh(row)
    return row


def due_now(cycle: str, oldest: date, now: date) -> bool:
    """Daily workers are due as soon as a day is unpaid; weekly ones once the week (to
    Saturday) is over."""
    if cycle == "daily":
        return True
    monday = now - timedelta(days=now.weekday())
    return oldest < monday or now.weekday() >= 5


def dues(db: Session, scope) -> list:
    """What is owed, one row per worker and place, oldest debt first."""
    q = (
        db.query(
            CasualWorker,
            CasualDay.place_id,
            func.sum(CasualDay.portion),
            func.sum(CasualDay.amount),
            func.min(CasualDay.work_date),
            func.max(CasualDay.work_date),
        )
        .join(CasualDay, CasualDay.worker_id == CasualWorker.id)
        .filter(CasualDay.payment_id.is_(None))
        .group_by(CasualWorker.id, CasualDay.place_id)
    )
    now = today()
    return [
        {
            "worker_id": w.id,
            "name": w.name,
            "pay_cycle": w.pay_cycle,
            "place_id": place,
            "days": days,
            "amount": amount,
            "from_date": first,
            "upto": last,
            "due_now": due_now(w.pay_cycle, first, now),
        }
        for w, place, days, amount, first, last in scope(q).order_by(
            func.min(CasualDay.work_date)
        )
    ]


def pay(db: Session, worker: CasualWorker, data, user_id) -> CasualPayment:
    """Pay every unpaid day of this worker at this place up to a date, all or nothing."""
    upto = data.upto or today()
    days = (
        db.query(CasualDay)
        .filter(
            CasualDay.worker_id == worker.id,
            CasualDay.place_id == data.place_id,
            CasualDay.payment_id.is_(None),
            CasualDay.work_date <= upto,
        )
        .with_for_update()
        .all()
    )
    total = sum((d.amount for d in days), Decimal("0"))
    if not days or total <= 0:
        raise HTTPException(status_code=409, detail="Nothing is owed up to that day")
    if data.expected is not None and money(data.expected) != money(total):
        raise HTTPException(
            status_code=409,
            detail=f"The amount owed is now {money(total)}: check the days and pay again",
        )
    first = min(d.work_date for d in days)
    expense = Expense(
        spent_on=today(),
        category=CATEGORY,
        amount=total,
        payee=worker.name,
        method=data.method,
        notes=f"{first} to {upto}",
        created_by=user_id,
    )
    db.add(expense)
    till = pos_service.current(db, data.place_id) if data.method == "cash" else None
    if till is not None:
        db.add(
            CashMovement(
                session_id=till.id,
                kind="pay_out",
                amount=total,
                reason=f"Casual labour: {worker.name}",
                created_by=user_id,
            )
        )
    db.flush()
    payment = CasualPayment(
        worker_id=worker.id,
        place_id=data.place_id,
        paid_on=today(),
        from_date=first,
        upto=upto,
        days=sum((d.portion for d in days), Decimal("0")),
        amount=total,
        method=data.method,
        expense_id=expense.id,
        till_session_id=till.id if till else None,
        paid_by=user_id,
    )
    db.add(payment)
    db.flush()
    for d in days:
        d.payment_id = payment.id
    audit.record(
        db,
        user_id,
        "casual_payments",
        payment.id,
        "pay",
        new={"worker": worker.name, "amount": total, "method": data.method},
    )
    db.commit()
    db.refresh(payment)
    return payment


def void(db: Session, payment_id, reason: str, user_id) -> CasualPayment:
    """Undo a wrong payment: the days are owed again and the expense is voided. Cash that came
    out of a till goes back into it while that till is still open."""
    p = (
        db.query(CasualPayment)
        .filter(CasualPayment.id == payment_id)
        .with_for_update()
        .first()
    )
    if not p:
        raise HTTPException(status_code=404, detail="Payment not found")
    if p.voided_at is not None:
        raise HTTPException(status_code=409, detail="This payment is already undone")
    now = datetime.now(timezone.utc)
    p.voided_at, p.voided_by, p.void_reason = now, user_id, reason
    expense = db.get(Expense, p.expense_id)
    if expense and expense.voided_at is None:
        expense.voided_at, expense.voided_by, expense.void_reason = now, user_id, reason
    if p.till_session_id:
        till = pos_service.get(db, p.till_session_id)
        if till.status == "open":
            db.add(
                CashMovement(
                    session_id=till.id,
                    kind="pay_in",
                    amount=p.amount,
                    reason="Casual labour payment undone",
                    created_by=user_id,
                )
            )
    for d in db.query(CasualDay).filter(CasualDay.payment_id == p.id):
        d.payment_id = None
    audit.record(db, user_id, "casual_payments", p.id, "void", new={"reason": reason})
    db.commit()
    db.refresh(p)
    return p
