"""Money borrowed from people and paid back.

The money borrowed is not income and paying it back is not a cost, so neither shows in
profit; the ledger carries what is still owed. Interest is a real cost, so it is written
as an expense and profit and the accounts follow.
"""

from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.expense import Expense
from app.models.loan import Loan, LoanRepayment, LoanUse
from app.services import audit, loan_interest
from app.services.profit_service import india_today

ZERO = Decimal("0.00")


def _not_future(day: date) -> None:
    if day > india_today():
        raise HTTPException(status_code=422, detail="That day has not come yet")


def _locked(db: Session, model, row_id, what: str):
    row = db.query(model).filter(model.id == row_id).with_for_update().first()
    if not row:
        raise HTTPException(status_code=404, detail=f"{what} not found")
    return row


def _live_repayments(db: Session, loan_id) -> list:
    return (
        db.query(LoanRepayment)
        .filter(LoanRepayment.loan_id == loan_id, LoanRepayment.voided_at.is_(None))
        .order_by(LoanRepayment.paid_on, LoanRepayment.created_at)
        .all()
    )


def _live_uses(db: Session, loan_id) -> list:
    return (
        db.query(LoanUse)
        .filter(LoanUse.loan_id == loan_id, LoanUse.voided_at.is_(None))
        .order_by(LoanUse.used_on, LoanUse.created_at)
        .all()
    )


def view(db: Session, loan: Loan, as_of: date = None) -> dict:
    """The loan with what is paid and owed; interest is counted up to `as_of` (today)."""
    repayments = _live_repayments(db, loan.id)
    repaid = sum((r.principal for r in repayments), ZERO)
    day = as_of or india_today()
    principal, interest = loan_interest.position(
        loan, [(r.paid_on, r.principal, r.interest) for r in repayments], day
    )
    if loan.voided_at:
        principal, interest = ZERO, ZERO
    due_on, interest_for_term = loan_interest.term(loan)
    uses = _live_uses(db, loan.id)
    by_area = {}
    if not loan.voided_at:
        for row in uses:
            by_area[row.area] = by_area.get(row.area, ZERO) + row.amount
    used = sum(by_area.values(), ZERO)
    return {
        **{c.name: getattr(loan, c.name) for c in Loan.__table__.columns},
        "as_of": day,
        "interest_due": interest,
        "total_due": principal + interest,
        "interest_a_month": loan_interest.a_month(
            loan, ZERO if loan.voided_at else loan.amount - repaid
        ),
        "due_on": due_on,
        "interest_for_term": interest_for_term,
        "total_for_term": (
            None if interest_for_term is None else loan.amount + interest_for_term
        ),
        "repaid": repaid,
        "interest_paid": sum((r.interest for r in repayments), ZERO),
        "owed": ZERO if loan.voided_at else loan.amount - repaid,
        "repayments": repayments,
        "uses": uses,
        "used": used,
        "unused": ZERO if loan.voided_at else loan.amount - used,
        "used_by_area": by_area,
    }


def list_loans(db: Session, include_voided: bool = False, as_of: date = None) -> list:
    q = db.query(Loan)
    if not include_voided:
        q = q.filter(Loan.voided_at.is_(None))
    rows = q.order_by(Loan.taken_on.desc(), Loan.created_at.desc()).all()
    return [view(db, loan, as_of) for loan in rows]


def quote(data) -> dict:
    """What a loan on these terms would cost, before taking it."""
    loan = Loan(taken_on=data.taken_on or india_today(), **data.terms())
    due_on, interest = loan_interest.term(loan)
    return {
        "due_on": due_on,
        "interest_a_month": loan_interest.a_month(loan, loan.amount),
        "interest": interest,
        "total": loan.amount + interest,
    }


def borrow(db: Session, data, user_id) -> dict:
    _not_future(data.taken_on)
    loan = Loan(created_by=user_id, **data.model_dump())
    db.add(loan)
    db.flush()
    audit.record(
        db,
        user_id,
        "loans",
        loan.id,
        "borrow",
        new={"lender": loan.lender_name, "amount": loan.amount},
    )
    db.commit()
    return view(db, loan)


def update(db: Session, loan_id, data, user_id) -> dict:
    """Put right a loan typed wrong. Payments already made stay, so the new terms must
    still hold them; the ledger reverses the old entry and posts the corrected one."""
    _not_future(data.taken_on)
    loan = _locked(db, Loan, loan_id, "Loan")
    if loan.voided_at is not None:
        raise HTTPException(status_code=409, detail="This loan was undone")
    paid = _live_repayments(db, loan.id)
    if paid and data.taken_on > paid[0].paid_on:
        raise HTTPException(
            status_code=422, detail="Money was paid back before that day"
        )
    repaid = sum((r.principal for r in paid), ZERO)
    if data.amount < repaid:
        raise HTTPException(
            status_code=422, detail=f"{repaid} has already been paid back"
        )
    uses = _live_uses(db, loan.id)
    if uses and data.taken_on > uses[0].used_on:
        raise HTTPException(status_code=422, detail="Money was used before that day")
    used = sum((r.amount for r in uses), ZERO)
    if data.amount < used:
        raise HTTPException(
            status_code=422, detail=f"{used} of this loan is already marked as used"
        )
    new = data.model_dump()
    old = {k: getattr(loan, k) for k, v in new.items() if getattr(loan, k) != v}
    for key, value in new.items():
        setattr(loan, key, value)
    for row in paid:  # the interest expenses name the lender
        if row.expense_id:
            db.get(Expense, row.expense_id).payee = loan.lender_name
    audit.record(
        db,
        user_id,
        "loans",
        loan.id,
        "update",
        old=old,
        new={k: new[k] for k in old},
    )
    db.commit()
    return view(db, loan)


def repay(db: Session, loan_id, data, user_id) -> dict:
    _not_future(data.paid_on)
    loan = _locked(db, Loan, loan_id, "Loan")
    if loan.voided_at is not None:
        raise HTTPException(status_code=409, detail="This loan was undone")
    if data.paid_on < loan.taken_on:
        raise HTTPException(
            status_code=422, detail="That is before the money was borrowed"
        )
    owed = view(db, loan)["owed"]
    if data.principal > owed:
        raise HTTPException(status_code=422, detail=f"Only {owed} is still owed")
    expense = None
    if data.interest > 0:
        expense = Expense(
            spent_on=data.paid_on,
            category="Loan interest",
            amount=data.interest,
            payee=loan.lender_name,
            method=data.method,
            notes=data.note,
            created_by=user_id,
        )
        db.add(expense)
        db.flush()
    row = LoanRepayment(
        loan_id=loan.id,
        expense_id=expense.id if expense else None,
        created_by=user_id,
        **data.model_dump(),
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        user_id,
        "loan_repayments",
        row.id,
        "repay",
        new={
            "lender": loan.lender_name,
            "principal": row.principal,
            "interest": row.interest,
        },
    )
    db.commit()
    return view(db, loan)


def add_use(db: Session, loan_id, data, user_id) -> dict:
    """Say where part of a loan went. The loan is locked, so two entries made at once
    cannot use more than was borrowed."""
    _not_future(data.used_on)
    loan = _locked(db, Loan, loan_id, "Loan")
    if loan.voided_at is not None:
        raise HTTPException(status_code=409, detail="This loan was undone")
    if data.used_on < loan.taken_on:
        raise HTTPException(
            status_code=422, detail="That is before the money was borrowed"
        )
    unused = view(db, loan)["unused"]
    if data.amount > unused:
        raise HTTPException(
            status_code=422, detail=f"Only {unused} of this loan is not yet used"
        )
    row = LoanUse(loan_id=loan.id, created_by=user_id, **data.model_dump())
    db.add(row)
    db.flush()
    audit.record(
        db,
        user_id,
        "loan_uses",
        row.id,
        "use",
        new={"lender": loan.lender_name, "area": row.area, "amount": row.amount},
    )
    db.commit()
    return view(db, loan)


def _mark_void(db: Session, row, reason: str, user_id) -> None:
    if row.voided_at is not None:
        raise HTTPException(status_code=409, detail="This entry is already undone")
    row.voided_at = datetime.now(timezone.utc)
    row.voided_by, row.void_reason = user_id, reason
    audit.record(db, user_id, row.__tablename__, row.id, "void", new={"reason": reason})


def void_loan(db: Session, loan_id, reason: str, user_id) -> dict:
    loan = _locked(db, Loan, loan_id, "Loan")
    if _live_repayments(db, loan.id):
        raise HTTPException(status_code=409, detail="Undo its repayments first")
    _mark_void(db, loan, reason, user_id)
    db.commit()
    return view(db, loan)


def void_repayment(db: Session, repayment_id, reason: str, user_id) -> dict:
    row = _locked(db, LoanRepayment, repayment_id, "Repayment")
    _mark_void(db, row, reason, user_id)
    expense = db.get(Expense, row.expense_id) if row.expense_id else None
    if expense and expense.voided_at is None:
        expense.voided_at = row.voided_at
        expense.voided_by, expense.void_reason = user_id, reason
    db.commit()
    return view(db, db.get(Loan, row.loan_id))


def void_use(db: Session, use_id, reason: str, user_id) -> dict:
    row = _locked(db, LoanUse, use_id, "Entry")
    _mark_void(db, row, reason, user_id)
    db.commit()
    return view(db, db.get(Loan, row.loan_id))
