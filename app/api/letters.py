"""
Official letters: quotation, order confirmation with its advance receipt, purchase
receipt (a piece bought from another artisan) and the certificate of a finished temple
restoration. Each is numbered once (QTN-2026-27-0001), saved as a snapshot, and printed as
a PDF on the shop's letterhead. A wrong letter is edited (same number, same date) or
voided; only a void letter can be deleted, and what it said is kept in the audit log.

Who may issue and see each kind is in the letters:<kind>:issue permissions: the owner all of them, a
manager all but certificates, sales only quotations and order confirmations.
"""

import json
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Any, Dict, List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import or_

from app.db.deps import get_current_user, get_uow
from app.iam import service as iam
from app.iam.service import require
from app.models.letter import KINDS, Letter
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.services import audit, letter_pdf_service, letter_service

router = APIRouter(prefix="/letters", tags=["Letters"])

Kind = Literal["quotation", "order_confirmation", "purchase_receipt", "completion_certificate", "offer_letter", "payslip", "experience_letter", "appointment_letter", "salary_certificate", "salary_revision", "warning_letter", "registration_details", "resignation_acceptance", "exit_checklist", "final_settlement", "purchase_order"]  # fmt: skip
assert set(Kind.__args__) == set(KINDS)


class ProfileIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    tagline: Optional[str] = Field(default=None, max_length=160)
    address: Optional[str] = Field(default=None, max_length=300)
    phone: Optional[str] = Field(default=None, max_length=60)
    email: Optional[str] = Field(default=None, max_length=120)
    gstin: Optional[str] = Field(default=None, max_length=20)
    signatory_name: Optional[str] = Field(default=None, max_length=120)
    signatory_title: Optional[str] = Field(default=None, max_length=120)
    footer_note: Optional[str] = Field(default=None, max_length=240)


class QuotationLine(BaseModel):
    description: str = Field(min_length=1, max_length=300)
    quantity: int = Field(default=1, ge=1, le=10000)
    unit_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class QuotationIn(BaseModel):
    customer_id: Optional[UUID] = None
    party_name: Optional[str] = Field(default=None, max_length=120)
    party_phone: Optional[str] = Field(default=None, max_length=40)
    party_address: Optional[str] = Field(default=None, max_length=300)
    order_id: Optional[UUID] = (
        None  # links the quotation; supplies the lines if none given
    )
    subject: Optional[str] = Field(default=None, max_length=200)
    lines: List[QuotationLine] = Field(default_factory=list, max_length=50)
    valid_days: Optional[int] = Field(default=None, ge=1, le=365)  # None: usual
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)
    terms: Optional[List[str]] = Field(default=None, max_length=10)


class PurchaseOrderLine(BaseModel):
    description: str = Field(min_length=1, max_length=300)
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=3)
    unit: str = Field(default="nos", min_length=1, max_length=20)
    rate: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class PurchaseOrderIn(BaseModel):
    supplier_id: Optional[UUID] = None
    party_name: Optional[str] = Field(default=None, max_length=120)
    party_phone: Optional[str] = Field(default=None, max_length=40)
    party_address: Optional[str] = Field(default=None, max_length=300)
    party_gstin: Optional[str] = Field(default=None, max_length=20)
    lines: List[PurchaseOrderLine] = Field(min_length=1, max_length=50)
    deliver_by: Optional[date] = None
    deliver_to: Optional[str] = Field(default=None, max_length=300)
    payment_terms: Optional[str] = Field(default=None, max_length=200)
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class OrderConfirmationIn(BaseModel):
    order_id: UUID
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class PurchaseReceiptIn(BaseModel):
    supplier_id: Optional[UUID] = None
    seller_name: Optional[str] = Field(default=None, max_length=120)
    seller_phone: Optional[str] = Field(default=None, max_length=40)
    seller_address: Optional[str] = Field(default=None, max_length=300)
    item_id: Optional[UUID] = None
    description: str = Field(min_length=1, max_length=300)
    quantity: int = Field(default=1, ge=1, le=10000)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    paid_on: Optional[date] = None
    method: str = Field(default="cash", min_length=1, max_length=30)
    reference: Optional[str] = Field(default=None, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=1000)


class CompletionIn(BaseModel):
    restoration_id: UUID
    work_done: str = Field(min_length=1, max_length=2000)
    completed_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class OfferLetterIn(BaseModel):
    user_id: UUID
    designation: Optional[str] = Field(default=None, max_length=80)
    joining_date: Optional[date] = None  # default: the date on the staff record
    pay_type: Optional[Literal["daily", "weekly", "monthly", "hourly"]] = None
    pay_amount: Optional[Decimal] = Field(default=None, gt=0, max_digits=12, decimal_places=2)  # fmt: skip
    probation_months: Optional[int] = Field(default=None, ge=0, le=24)  # None: usual
    notice_days: int = Field(default=30, ge=0, le=180)
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)
    terms: Optional[List[str]] = Field(default=None, max_length=12)


class PayslipIn(BaseModel):
    payment_id: UUID


class ExperienceLetterIn(BaseModel):
    user_id: UUID
    designation: Optional[str] = Field(default=None, max_length=80)
    remarks: Optional[str] = Field(default=None, max_length=1000)
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class AppointmentLetterIn(OfferLetterIn):
    pass


class SalaryCertificateIn(BaseModel):
    user_id: UUID
    designation: Optional[str] = Field(default=None, max_length=80)
    purpose: Optional[str] = Field(default=None, max_length=120)  # e.g. a bank loan
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class SalaryRevisionIn(BaseModel):
    user_id: UUID
    designation: Optional[str] = Field(default=None, max_length=80)
    new_amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    pay_type: Optional[Literal["daily", "weekly", "monthly", "hourly"]] = None
    effective_from: date
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class WarningLetterIn(BaseModel):
    user_id: UUID
    designation: Optional[str] = Field(default=None, max_length=80)
    incident: str = Field(min_length=5, max_length=1500)
    incident_date: Optional[date] = None
    expected: Optional[str] = Field(default=None, max_length=500)
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class RegistrationDetailsIn(BaseModel):
    user_id: UUID
    designation: Optional[str] = Field(default=None, max_length=80)
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class ResignationAcceptanceIn(BaseModel):
    user_id: UUID
    designation: Optional[str] = Field(default=None, max_length=80)
    resigned_on: date  # when they handed in their resignation
    last_working_date: Optional[date] = None  # default: the date on the staff record
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class ExitChecklistIn(BaseModel):
    user_id: UUID
    designation: Optional[str] = Field(default=None, max_length=80)
    # None or empty: the usual list
    items: Optional[List[Annotated[str, Field(max_length=200)]]] = Field(default=None, max_length=20)  # fmt: skip
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class FinalSettlementIn(BaseModel):
    user_id: UUID
    designation: Optional[str] = Field(default=None, max_length=80)
    issued_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class VoidIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


class LetterOut(BaseModel):
    id: UUID
    number: str
    kind: str
    kind_label: str
    status: str
    issued_on: date
    subject: str
    party_name: str
    amount: Optional[Decimal]
    order_id: Optional[UUID]
    item_id: Optional[UUID]
    restoration_id: Optional[UUID]
    supplier_id: Optional[UUID]
    created_at: datetime
    voided_at: Optional[datetime]
    void_reason: Optional[str]


class LetterDetail(LetterOut):
    payload: Dict[str, Any]


def any_letter_user(
    user: User = Depends(get_current_user), uow: AbstractUnitOfWork = Depends(get_uow)
) -> User:
    """Anyone who may issue at least one kind of letter (and so see those kinds)."""
    if not letter_service.kinds_for(uow.session, user):
        raise HTTPException(
            status_code=403,
            detail="Operation not permitted. Missing permission: letters:<kind>:issue",
        )
    return user


def _out(letter: Letter) -> dict:
    return {**{c.name: getattr(letter, c.name) for c in Letter.__table__.columns}, "kind_label": KINDS[letter.kind][1]}  # fmt: skip


def _letter(uow: AbstractUnitOfWork, user: User, letter_id: UUID) -> Letter:
    """A letter this user may see; one they may not is simply not found."""
    letter = uow.session.get(Letter, letter_id)
    if not letter or not iam.allowed(uow.session, user, f"letters:{letter.kind}:issue"):
        raise HTTPException(status_code=404, detail="Letter not found")
    return letter


def _issue(uow, user, kind, builder, data) -> dict:
    with uow:
        letter = builder(uow.session, user, data)
        uow.commit()
    uow.refresh(letter)
    return _out(letter)


# ---------------------------------------------------------------- letterhead
@router.get("/profile", response_model=ProfileIn)
def get_profile(
    user: User = Depends(any_letter_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return letter_service.get_profile(uow.session)


@router.put("/profile", response_model=ProfileIn)
def put_profile(
    req: ProfileIn,
    user: User = Depends(require("letters:profile:write")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    with uow:
        profile = letter_service.save_profile(uow.session, req.model_dump(exclude_unset=True))  # fmt: skip
        uow.commit()
    return profile


# ------------------------------------------------------------------- issuing
@router.post("/quotation", response_model=LetterOut, status_code=201)
def issue_quotation(
    req: QuotationIn,
    user: User = Depends(require("letters:quotation:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "quotation", letter_service.issue_quotation, req)


@router.post("/order-confirmation", response_model=LetterOut, status_code=201)
def issue_order_confirmation(
    req: OrderConfirmationIn,
    user: User = Depends(require("letters:order_confirmation:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "order_confirmation", letter_service.issue_order_confirmation, req)  # fmt: skip


@router.post("/purchase-receipt", response_model=LetterOut, status_code=201)
def issue_purchase_receipt(
    req: PurchaseReceiptIn,
    user: User = Depends(require("letters:purchase_receipt:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "purchase_receipt", letter_service.issue_purchase_receipt, req)  # fmt: skip


@router.post("/completion-certificate", response_model=LetterOut, status_code=201)
def issue_completion_certificate(
    req: CompletionIn,
    user: User = Depends(require("letters:completion_certificate:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "completion_certificate", letter_service.issue_completion_certificate, req)  # fmt: skip


@router.post("/offer-letter", response_model=LetterOut, status_code=201)
def issue_offer_letter(
    req: OfferLetterIn,
    user: User = Depends(require("letters:offer_letter:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "offer_letter", letter_service.issue_offer_letter, req)


@router.post("/payslip", response_model=LetterOut, status_code=201)
def issue_payslip(
    req: PayslipIn,
    user: User = Depends(require("letters:payslip:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The payslip of one pay-out. Asking again for the same pay-out returns the same slip."""
    return _issue(uow, user, "payslip", letter_service.issue_payslip, req)


@router.post("/experience-letter", response_model=LetterOut, status_code=201)
def issue_experience_letter(
    req: ExperienceLetterIn,
    user: User = Depends(require("letters:experience_letter:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "experience_letter", letter_service.issue_experience_letter, req)  # fmt: skip


@router.post("/appointment-letter", response_model=LetterOut, status_code=201)
def issue_appointment_letter(
    req: AppointmentLetterIn,
    user: User = Depends(require("letters:appointment_letter:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(
        uow, user, "appointment_letter", letter_service.issue_appointment_letter, req
    )


@router.post("/salary-certificate", response_model=LetterOut, status_code=201)
def issue_salary_certificate(
    req: SalaryCertificateIn,
    user: User = Depends(require("letters:salary_certificate:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(
        uow, user, "salary_certificate", letter_service.issue_salary_certificate, req
    )


@router.post("/salary-revision", response_model=LetterOut, status_code=201)
def issue_salary_revision(
    req: SalaryRevisionIn,
    user: User = Depends(require("letters:salary_revision:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(
        uow, user, "salary_revision", letter_service.issue_salary_revision, req
    )


@router.post("/warning-letter", response_model=LetterOut, status_code=201)
def issue_warning_letter(
    req: WarningLetterIn,
    user: User = Depends(require("letters:warning_letter:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "warning_letter", letter_service.issue_warning_letter, req)


@router.post("/registration-details", response_model=LetterOut, status_code=201)
def issue_registration_details(
    req: RegistrationDetailsIn,
    user: User = Depends(require("letters:registration_details:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(
        uow,
        user,
        "registration_details",
        letter_service.issue_registration_details,
        req,
    )


@router.post("/purchase-order", response_model=LetterOut, status_code=201)
def issue_purchase_order(
    req: PurchaseOrderIn,
    user: User = Depends(require("letters:purchase_order:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "purchase_order", letter_service.issue_purchase_order, req)  # fmt: skip


@router.post("/resignation-acceptance", response_model=LetterOut, status_code=201)
def issue_resignation_acceptance(
    req: ResignationAcceptanceIn,
    user: User = Depends(require("letters:resignation_acceptance:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "resignation_acceptance", letter_service.issue_resignation_acceptance, req)  # fmt: skip


@router.post("/exit-checklist", response_model=LetterOut, status_code=201)
def issue_exit_checklist(
    req: ExitChecklistIn,
    user: User = Depends(require("letters:exit_checklist:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "exit_checklist", letter_service.issue_exit_checklist, req)  # fmt: skip


@router.post("/final-settlement", response_model=LetterOut, status_code=201)
def issue_final_settlement(
    req: FinalSettlementIn,
    user: User = Depends(require("letters:final_settlement:issue")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    return _issue(uow, user, "final_settlement", letter_service.issue_final_settlement, req)  # fmt: skip


# ------------------------------------------------------------------- reading
@router.get("", response_model=List[LetterOut])
def list_letters(
    kind: Optional[Kind] = Query(default=None),
    status: Optional[Literal["issued", "void"]] = Query(default=None),
    order_id: Optional[UUID] = Query(default=None),
    restoration_id: Optional[UUID] = Query(default=None),
    search: Optional[str] = Query(
        default=None, description="number, name or subject contains this"
    ),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(any_letter_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    query = uow.session.query(Letter).filter(Letter.kind.in_(letter_service.kinds_for(uow.session, user)))  # fmt: skip
    if kind:
        query = query.filter(Letter.kind == kind)
    if status:
        query = query.filter(Letter.status == status)
    if order_id:
        query = query.filter(Letter.order_id == order_id)
    if restoration_id:
        query = query.filter(Letter.restoration_id == restoration_id)
    if search and search.strip():
        like = f"%{search.strip()}%"
        query = query.filter(or_(Letter.number.ilike(like), Letter.party_name.ilike(like), Letter.subject.ilike(like)))  # fmt: skip
    rows = query.order_by(Letter.created_at.desc()).offset(offset).limit(limit).all()
    return [_out(x) for x in rows]


@router.get("/{letter_id}", response_model=LetterDetail)
def get_letter(
    letter_id: UUID,
    user: User = Depends(any_letter_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    letter = _letter(uow, user, letter_id)
    return {**_out(letter), "payload": letter.payload}


@router.get("/{letter_id}/pdf")
def letter_pdf(
    letter_id: UUID,
    user: User = Depends(any_letter_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    letter = _letter(uow, user, letter_id)
    return Response(
        content=letter_pdf_service.render(letter),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{letter.number}.pdf"'},
    )


@router.post("/{letter_id}/void", response_model=LetterOut)
def void_letter(
    letter_id: UUID,
    req: VoidIn,
    user: User = Depends(require("letters:letter:void")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    letter = _letter(uow, user, letter_id)
    if letter.status == "void":
        raise HTTPException(status_code=409, detail="This letter is already void")
    with uow:
        letter.status = "void"
        letter.voided_at = datetime.now(timezone.utc)
        letter.voided_by = user.id
        letter.void_reason = req.reason.strip()
        uow.commit()
    uow.refresh(letter)
    return _out(letter)


# ------------------------------------------------------------ editing, deleting
INPUTS = {
    "quotation": QuotationIn,
    "purchase_order": PurchaseOrderIn,
    "order_confirmation": OrderConfirmationIn,
    "purchase_receipt": PurchaseReceiptIn,
    "completion_certificate": CompletionIn,
    "offer_letter": OfferLetterIn,
    "payslip": PayslipIn,
    "experience_letter": ExperienceLetterIn,
    "appointment_letter": AppointmentLetterIn,
    "salary_certificate": SalaryCertificateIn,
    "salary_revision": SalaryRevisionIn,
    "warning_letter": WarningLetterIn,
    "registration_details": RegistrationDetailsIn,
    "resignation_acceptance": ResignationAcceptanceIn,
    "exit_checklist": ExitChecklistIn,
    "final_settlement": FinalSettlementIn,
}


def _snapshot(letter: Letter) -> dict:
    return {
        "number": letter.number,
        "status": letter.status,
        "issued_on": letter.issued_on,
        "subject": letter.subject,
        "party_name": letter.party_name,
        "amount": letter.amount,
        "payload": letter.payload,
    }


@router.put("/{letter_id}", response_model=LetterOut)
def edit_letter(
    letter_id: UUID,
    body: Dict[str, Any] = Body(
        ..., description="The same details as when this kind of letter was issued"
    ),
    user: User = Depends(any_letter_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Change an issued letter: send it again with the new details (the body of its own
    kind: quotation, order confirmation, purchase receipt or completion certificate).
    The number, the issue date and the letterhead stay, and the old wording goes to the
    audit log. A void letter cannot be edited. Whoever may issue the kind may edit it.
    """
    letter = _letter(uow, user, letter_id)
    try:
        data = INPUTS[letter.kind].model_validate(body)
    except ValidationError as e:
        raise HTTPException(
            status_code=422,
            detail=json.loads(e.json(include_url=False, include_context=False, include_input=False)),  # fmt: skip
        ) from None
    with uow:
        old = _snapshot(letter)
        letter = letter_service.edit_letter(uow.session, user, letter, data)
        audit.record(uow.session, user.id, "letters", letter.id, "edit", old=old, new=_snapshot(letter))  # fmt: skip
        uow.commit()
    uow.refresh(letter)
    return _out(letter)


@router.delete("/{letter_id}", status_code=204)
def delete_letter(
    letter_id: UUID,
    user: User = Depends(require("letters:letter:delete")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Remove a void letter for good (owner). An issued letter must be voided first, with
    a reason, so the numbers that were handed out always have a story; what the deleted
    letter said is kept in the audit log.
    """
    letter = _letter(uow, user, letter_id)
    if letter.status != "void":
        raise HTTPException(
            status_code=409,
            detail="Void this letter first (with a reason); then it can be deleted",
        )
    with uow:
        audit.record(uow.session, user.id, "letters", letter.id, "delete", old={**_snapshot(letter), "void_reason": letter.void_reason})  # fmt: skip
        uow.session.delete(letter)
        uow.commit()
    return Response(status_code=204)
