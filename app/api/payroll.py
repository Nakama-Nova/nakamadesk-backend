from datetime import date
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.db.deps import get_current_user, get_db
from app.iam import service as iam
from app.iam.service import require
from app.models.payroll import PayrollPayment
from app.models.user import User
from app.schemas.cancel import CancelRequest
from app.schemas.hr import PayslipRequest
from app.schemas.money import (
    AdvanceCreate,
    AdvanceLedger,
    AdvanceResponse,
    MyPayroll,
    OwedSummary,
    PaymentResponse,
    PayRequest,
    WorkEntryCreate,
    WorkEntryResponse,
)
from app.services import letter_pdf_service, letter_service, payroll_service
from app.utils.paging import Page

router = APIRouter(prefix="/payroll", tags=["Payroll"])

READ_ALL = "payroll:records:read_all"  # others see only their own


@router.get("/me", response_model=MyPayroll)
def my_payroll(
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """What I am owed, my advance balance and my latest pay-outs. Any staff."""
    return payroll_service.my_payroll(db, db.get(User, current_user.id))


@router.get("/summary", response_model=List[OwedSummary])
def everyone_owed(
    db: Session = Depends(get_db),
    current_user: User = Depends(require("payroll:summary:read")),
):
    """Every active person: what they are owed and what they owe back."""
    return payroll_service.everyone_owed(db)


@router.post("/work-entries", response_model=WorkEntryResponse, status_code=201)
def add_work_entry(
    data: WorkEntryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("payroll:entry:write")),
):
    """Pay by the piece, overtime hours or a bonus, on top of the daily wage."""
    return payroll_service.create_work_entry(db, current_user, data)


@router.get("/work-entries", response_model=List[WorkEntryResponse])
def list_work_entries(
    user_id: Optional[UUID] = Query(None),
    status: Optional[str] = Query(None, pattern="^(pending|paid)$"),
    page: Page = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not iam.allowed(db, current_user, READ_ALL):
        user_id = current_user.id  # everyone else sees only their own
    return payroll_service.list_work_entries(db, user_id, status, page)


@router.delete("/work-entries/{entry_id}", status_code=204)
def delete_work_entry(
    entry_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("payroll:entry:write")),
):
    """Remove a mistaken entry. Only while it is still unpaid."""
    payroll_service.delete_work_entry(db, entry_id)


@router.post("/advances", response_model=AdvanceResponse, status_code=201)
def add_advance(
    data: AdvanceCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("payroll:advance:write")),
):
    """Lend money to staff (kind=advance) or record a cash repayment (kind=recovery)."""
    return payroll_service.add_advance(db, current_user, data)


@router.post("/advances/{advance_id}/void", response_model=AdvanceResponse)
def void_advance(
    advance_id: UUID,
    body: CancelRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("payroll:advance:void")),
):
    """Take back an advance or repayment entered wrongly. It is kept, with the reason."""
    return payroll_service.void_advance(db, current_user, advance_id, body.reason)


@router.get("/advances/{user_id}", response_model=AdvanceLedger)
def advance_ledger(
    user_id: UUID,
    include_voided: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not iam.allowed(db, current_user, READ_ALL) and user_id != current_user.id:
        user_id = current_user.id
    return payroll_service.advance_ledger(db, user_id, include_voided)


@router.post("/pay", response_model=PaymentResponse, status_code=201)
def pay(
    data: PayRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("payroll:payment:create")),
):
    """
    Pay one person everything earned up to a date, optionally taking back part of
    an advance. This is what marks wages paid and counts them in the profit report.
    """
    return payroll_service.pay(db, current_user, data)


@router.get("/payments", response_model=List[PaymentResponse])
def list_payments(
    user_id: Optional[UUID] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    include_voided: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not iam.allowed(db, current_user, READ_ALL):
        user_id = current_user.id
    return payroll_service.list_payments(
        db, user_id, start_date, end_date, limit, offset, include_voided
    )


@router.post("/payments/{payment_id}/void", response_model=PaymentResponse)
def void_payment(
    payment_id: UUID,
    body: CancelRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("payroll:payment:void")),
):
    """Undo a pay-out: what it covered is owed again. It is kept, with the reason."""
    return payroll_service.void_payment(db, current_user, payment_id, body.reason)


@router.get("/payments/{payment_id}/payslip.pdf")
def payslip_pdf(
    payment_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    The payslip of one pay-out as a PDF: made the first time it is asked for and the same
    afterwards. You can open your own; seeing anyone's needs payroll:records:read_all.
    """
    pay = db.get(PayrollPayment, payment_id)
    if not pay or (
        pay.user_id != current_user.id and not iam.allowed(db, current_user, READ_ALL)
    ):
        raise HTTPException(status_code=404, detail="Pay-out not found")
    letter = letter_service.issue_payslip(
        db, db.get(User, current_user.id), PayslipRequest(payment_id=payment_id)
    )
    db.commit()
    return Response(
        content=letter_pdf_service.render(letter),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{letter.number}.pdf"'},
    )
