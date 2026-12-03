"""
Pay for the people who work here: daily wages (from attendance), extra earnings
(per-piece jobs, overtime hours, bonuses) and advances, settled in one pay-out.

All money is Decimal rounded to 2 places. A pay-out is the only thing that marks
wages as paid, so the books and the "paid" flags cannot drift apart.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.attendance import Attendance
from app.models.daily_wage import DailyWage
from app.models.hr import Shift
from app.models.payroll import PayrollPayment, WorkEntry, WorkerAdvance
from app.models.user import User
from app.schemas.money import AdvanceCreate, PayRequest, WorkEntryCreate
from app.services import wage_service
from app.utils.paging import Page

CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("9999999999.99")  # what Numeric(12, 2) can hold


def _today() -> date:
    from app.services.profit_service import india_today  # it imports this module

    return india_today()


def q(value) -> Decimal:
    return Decimal(value).quantize(CENT)


def _user(db: Session, user_id: UUID, lock: bool = False) -> User:
    query = db.query(User).filter(User.id == user_id)
    user = (query.with_for_update() if lock else query).first()
    if not user:
        raise HTTPException(status_code=404, detail="Staff member not found")
    return user


def pending_daily(db: Session, user_id: UUID, through: Optional[date] = None):
    query = (
        db.query(func.coalesce(func.sum(DailyWage.amount), 0))
        .join(Attendance, DailyWage.attendance_id == Attendance.id)
        .filter(Attendance.user_id == user_id, DailyWage.payment_status == "pending")
    )
    if through:
        query = query.filter(Attendance.date <= through)
    return q(query.scalar())


def pending_extras(db: Session, user_id: UUID, through: Optional[date] = None):
    query = db.query(func.coalesce(func.sum(WorkEntry.amount), 0)).filter(
        WorkEntry.user_id == user_id, WorkEntry.status == "pending"
    )
    if through:
        query = query.filter(WorkEntry.work_date <= through)
    return q(query.scalar())


def advance_balance(db: Session, user_id: UUID) -> Decimal:
    total = (
        db.query(func.coalesce(func.sum(WorkerAdvance.amount), 0))
        .filter(WorkerAdvance.user_id == user_id, WorkerAdvance.voided_at.is_(None))
        .scalar()
    )
    return q(total)


def _days_in_pending_rows(db: Session, user_id: UUID):
    """Days of unpaid daily/hourly wages: present counts 1, half-day 0.5."""
    rows = (
        db.query(Attendance.status, func.count())
        .join(DailyWage, DailyWage.attendance_id == Attendance.id)
        .filter(
            Attendance.user_id == user_id,
            DailyWage.payment_status == "pending",
            DailyWage.amount
            > 0,  # a weekly/monthly person's days are counted by period
        )
        .group_by(Attendance.status)
        .all()
    )
    counts = {status: n for status, n in rows}
    return Decimal(counts.get("present", 0)) + Decimal(counts.get("half-day", 0)) / 2


def overtime_hours_suggested(db: Session, user: User) -> Decimal:
    """Hours worked past the shift end on days not yet paid. A hint, never paid by itself."""
    if not user.shift_id:
        return Decimal("0.00")
    shift = db.get(Shift, user.shift_id)
    if not shift or shift.end_time <= shift.start_time:
        return Decimal("0.00")
    paid_to = wage_service.last_paid_through(db, user.id)
    query = (
        db.query(Attendance)
        .outerjoin(DailyWage, DailyWage.attendance_id == Attendance.id)
        .filter(Attendance.user_id == user.id, Attendance.check_out.isnot(None))
    )
    if paid_to:
        query = query.filter(
            (DailyWage.payment_status == "pending") | (Attendance.date > paid_to)
        )
    else:
        query = query.filter(
            (DailyWage.payment_status.is_(None))
            | (DailyWage.payment_status == "pending")
        )
    total = Decimal(0)
    for row in query:
        local = wage_service.to_local(row.check_out)
        end = local.replace(
            hour=shift.end_time.hour,
            minute=shift.end_time.minute,
            second=0,
            microsecond=0,
        )
        if local > end:
            total += Decimal((local - end).total_seconds()) / 3600
    return q(total)


def owed_summary(db: Session, user: User) -> dict:
    wage_service.refresh_current(db, user)
    daily = pending_daily(db, user.id)
    payable = _days_in_pending_rows(db, user.id)
    unpaid = Decimal(0)
    if wage_service.has_salaried(db, user):
        period = wage_service.salaried_period(db, user)
        daily += period["amount"]
        payable += period["payable_days"]
        unpaid += period["unpaid_days"]
    extras = pending_extras(db, user.id)
    return {
        "user_id": user.id,
        "full_name": user.full_name,
        "username": user.username,
        "role": user.role,
        "pay_type": user.pay_type or "daily",
        "employment": user.employment or "full_time",
        "pending_daily": daily,
        "pending_extras": extras,
        "owed_gross": daily + extras,
        "advance_balance": advance_balance(db, user.id),
        "payable_days": payable,
        "unpaid_days": unpaid,
        "overtime_hours_suggested": overtime_hours_suggested(db, user),
    }


def everyone_owed(db: Session) -> List[dict]:
    users = (
        db.query(User)
        .filter(User.is_active.is_(True))
        .order_by(User.full_name, User.username)
        .all()
    )
    return [owed_summary(db, u) for u in users]


def my_payroll(db: Session, user: User) -> dict:
    entries = (
        db.query(WorkEntry)
        .filter(WorkEntry.user_id == user.id, WorkEntry.status == "pending")
        .order_by(WorkEntry.work_date.desc())
        .all()
    )
    return {
        **owed_summary(db, user),
        "pending_entries": entries,
        "recent_payments": list_payments(db, user.id, limit=10),
    }


def create_work_entry(db: Session, actor: User, data: WorkEntryCreate) -> WorkEntry:
    user = _user(db, data.user_id)
    quantity, rate = data.quantity, data.rate
    if data.kind == "bonus":
        quantity = Decimal("1")  # a bonus is one lump sum, the rate IS the amount
    if rate is None and data.kind == "overtime":
        rate = user.overtime_rate_per_hour
        if not rate:
            raise HTTPException(
                status_code=400,
                detail="No overtime rate set for this person. Enter the rate per hour.",
            )
    if rate is None or rate <= 0:
        raise HTTPException(status_code=400, detail="Enter a rate above zero")
    amount = q(quantity * rate)
    if amount <= 0 or amount > MAX_AMOUNT:
        raise HTTPException(status_code=400, detail="That amount is not valid")
    entry = WorkEntry(
        user_id=user.id,
        work_date=data.work_date,
        kind=data.kind,
        description=data.description.strip(),
        quantity=quantity,
        rate=q(rate),
        amount=amount,
        item_id=data.item_id,
        created_by=actor.id,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def delete_work_entry(db: Session, entry_id: UUID) -> None:
    entry = (
        db.query(WorkEntry).filter(WorkEntry.id == entry_id).with_for_update().first()
    )
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")
    if entry.status != "pending":
        raise HTTPException(status_code=409, detail="This entry has already been paid")
    db.delete(entry)
    db.commit()


def list_work_entries(
    db: Session,
    user_id: Optional[UUID],
    status: Optional[str],
    page: Optional[Page] = None,
) -> List[WorkEntry]:
    query = db.query(WorkEntry)
    if user_id:
        query = query.filter(WorkEntry.user_id == user_id)
    if status:
        query = query.filter(WorkEntry.status == status)
    query = query.order_by(
        WorkEntry.work_date.desc(), WorkEntry.created_at.desc(), WorkEntry.id
    )
    return (page.apply(query) if page else query).all()


def add_advance(db: Session, actor: User, data: AdvanceCreate) -> WorkerAdvance:
    user = _user(db, data.user_id, lock=True)  # serialises with pay-outs
    amount = q(data.amount)
    if data.kind == "recovery":
        balance = advance_balance(db, user.id)
        if amount > balance:
            raise HTTPException(
                status_code=400,
                detail=f"They only owe Rs {balance}; that is more than the advance outstanding",
            )
        amount = -amount
    row = WorkerAdvance(
        user_id=user.id,
        given_on=data.given_on,
        amount=amount,
        kind=data.kind,
        notes=data.notes,
        created_by=actor.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def advance_ledger(db: Session, user_id: UUID, include_voided: bool = False) -> dict:
    query = db.query(WorkerAdvance).filter(WorkerAdvance.user_id == user_id)
    if not include_voided:
        query = query.filter(WorkerAdvance.voided_at.is_(None))
    entries = query.order_by(
        WorkerAdvance.given_on.desc(), WorkerAdvance.created_at.desc()
    ).all()
    return {"balance": advance_balance(db, user_id), "entries": entries}


def pay(db: Session, actor: User, req: PayRequest) -> PayrollPayment:
    """
    Settle everything one person has earned up to `through`, taking back part of an
    advance if asked. Locks the person's row so two clicks cannot pay twice.
    """
    user = _user(db, req.user_id, lock=True)
    if req.through > _today() and wage_service.has_salaried(db, user):
        raise HTTPException(
            status_code=400,
            detail="A weekly or monthly person can be paid up to today at most",
        )
    wages = (
        db.query(DailyWage)
        .join(Attendance, DailyWage.attendance_id == Attendance.id)
        .filter(
            Attendance.user_id == user.id,
            DailyWage.payment_status == "pending",
            Attendance.date <= req.through,
        )
        .with_for_update(of=DailyWage)
        .all()
    )
    entries = (
        db.query(WorkEntry)
        .filter(
            WorkEntry.user_id == user.id,
            WorkEntry.status == "pending",
            WorkEntry.work_date <= req.through,
        )
        .with_for_update()
        .all()
    )
    gross_daily = q(sum((w.amount for w in wages), Decimal(0)))
    if wage_service.has_salaried(db, user):  # weekly/monthly pay for the whole period
        gross_daily += wage_service.salaried_period(db, user, req.through)["amount"]
    gross_extras = q(sum((e.amount for e in entries), Decimal(0)))
    gross = gross_daily + gross_extras
    if gross <= 0:
        raise HTTPException(status_code=400, detail="Nothing to pay up to that date")

    deduction = q(req.deduction)
    if deduction > gross:
        raise HTTPException(
            status_code=400, detail=f"Deduction is more than the pay due (Rs {gross})"
        )
    balance = advance_balance(db, user.id)
    if deduction > balance:
        raise HTTPException(
            status_code=400,
            detail=f"Deduction is more than the advance outstanding (Rs {balance})",
        )

    paid_on = req.paid_on or _today()
    payment = PayrollPayment(
        user_id=user.id,
        paid_on=paid_on,
        through=req.through,
        gross_daily=gross_daily,
        gross_extras=gross_extras,
        deductions=deduction,
        net_paid=gross - deduction,
        method=req.method,
        reference=req.reference,
        notes=req.notes,
        paid_by=actor.id,
    )
    db.add(payment)
    db.flush()  # need its id

    now = datetime.now(timezone.utc)
    for wage in wages:
        wage.payment_status = "paid"
        wage.paid_at = now
        wage.payment_id = payment.id
        wage.transaction_reference = req.reference
        wage.attendance.payment_status = "paid"
    for entry in entries:
        entry.status = "paid"
        entry.payment_id = payment.id
    if deduction > 0:
        db.add(
            WorkerAdvance(
                user_id=user.id,
                given_on=paid_on,
                amount=-deduction,
                kind="recovery",
                notes="Taken from pay-out",
                payment_id=payment.id,
                created_by=actor.id,
            )
        )
    db.commit()
    db.refresh(payment)
    return payment


def list_payments(
    db: Session,
    user_id: Optional[UUID],
    start: Optional[date] = None,
    end: Optional[date] = None,
    limit: int = 200,
    offset: int = 0,
    include_voided: bool = False,
) -> List[PayrollPayment]:
    query = db.query(PayrollPayment)
    if not include_voided:
        query = query.filter(PayrollPayment.voided_at.is_(None))
    if user_id:
        query = query.filter(PayrollPayment.user_id == user_id)
    if start:
        query = query.filter(PayrollPayment.paid_on >= start)
    if end:
        query = query.filter(PayrollPayment.paid_on <= end)
    return (
        query.order_by(
            PayrollPayment.paid_on.desc(),
            PayrollPayment.created_at.desc(),
            PayrollPayment.id,
        )
        .offset(offset)
        .limit(limit)
        .all()
    )


def _mark_voided(row, actor: User, reason: str) -> None:
    row.voided_at = datetime.now(timezone.utc)
    row.voided_by = actor.id
    row.void_reason = reason.strip()


def _to_void(db: Session, model, row_id: UUID, what: str):
    """The row to void, read again once the person is locked (as pay-outs lock them)."""
    row = db.get(model, row_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"{what} not found")
    _user(db, row.user_id, lock=True)
    db.refresh(row)
    if row.voided_at:
        raise HTTPException(status_code=409, detail="Already voided")
    return row


def void_advance(
    db: Session, actor: User, advance_id: UUID, reason: str
) -> WorkerAdvance:
    """An advance or cash repayment typed in wrongly: kept, but it stops counting."""
    row = _to_void(db, WorkerAdvance, advance_id, "Advance")
    if row.payment_id:
        raise HTTPException(
            status_code=409,
            detail="This was taken back in a pay-out: void the pay-out instead",
        )
    if advance_balance(db, row.user_id) - row.amount < 0:
        raise HTTPException(
            status_code=409,
            detail="Part of this advance has already been taken back: void that first",
        )
    _mark_voided(row, actor, reason)
    db.commit()
    db.refresh(row)
    return row


def void_payment(
    db: Session, actor: User, payment_id: UUID, reason: str
) -> PayrollPayment:
    """
    Undo a pay-out: its days and entries are owed again, an advance taken back in it is
    owed again, and its payslip is voided. The books reverse it at the next posting.
    Newest first, because a weekly or monthly wage is counted from the last pay-out.
    """
    payment = _to_void(db, PayrollPayment, payment_id, "Pay-out")
    newer = db.query(PayrollPayment.id).filter(
        PayrollPayment.user_id == payment.user_id,
        PayrollPayment.voided_at.is_(None),
        PayrollPayment.created_at > payment.created_at,
    )
    if newer.first():
        raise HTTPException(status_code=409, detail="Void the later pay-out first")
    for wage in db.query(DailyWage).filter(DailyWage.payment_id == payment.id):
        wage.payment_status = "pending"
        wage.paid_at = wage.payment_id = wage.transaction_reference = None
        wage.attendance.payment_status = "pending"
    for entry in db.query(WorkEntry).filter(WorkEntry.payment_id == payment.id):
        entry.status, entry.payment_id = "pending", None
    for row in db.query(WorkerAdvance).filter(WorkerAdvance.payment_id == payment.id):
        _mark_voided(row, actor, reason)
    # imported late: letters reach app.db.deps, which imports this module via profit
    from app.services import letter_service

    letter_service.void_payslips(db, actor, payment.id, reason)
    _mark_voided(payment, actor, reason)
    db.commit()
    db.refresh(payment)
    return payment
