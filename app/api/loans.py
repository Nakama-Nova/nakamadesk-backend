"""Money borrowed from relatives and others, against gold or from a bank. Whoever may read the ledger may read these;
only whoever may write it (the owner) records or undoes them."""

from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import require
from app.models.user import User
from app.services import loan_service as svc

router = APIRouter(prefix="/finance/loans", tags=["Loans"])

READ, WRITE = "finance:ledger:read", "finance:ledger:write"
Method = Literal["cash", "upi", "bank", "cheque"]
Source = Literal["relative", "friend", "gold", "bank", "finance", "other"]
Area = Literal["demolition", "timber", "carving", "furniture", "other"]


def _amount(**kw):
    return Field(max_digits=12, decimal_places=2, **kw)


class Terms(BaseModel):
    """`rate` is rupees per 100 a month (2 = "2 rupee vaddi") or percent a year, as
    `rate_basis` says. Compound interest is added to the loan every `compound_every`
    months."""

    amount: Decimal = _amount(gt=0)
    interest_type: Literal["none", "simple", "compound"] = "none"
    rate: Decimal = Field(default=Decimal(0), ge=0, max_digits=8, decimal_places=3)
    rate_basis: Literal["per_100_month", "percent_year"] = "per_100_month"
    compound_every: Literal[1, 3, 6, 12] = 12
    months: Optional[int] = Field(default=None, ge=1, le=600)

    @model_validator(mode="after")
    def rate_matches_interest(self):
        if (self.interest_type == "none") != (self.rate == 0):
            raise ValueError("Give a rate with interest, and none without it")
        if self.rate > (100 if self.rate_basis == "per_100_month" else 1200):
            raise ValueError("That rate is too high to be right")
        return self

    def terms(self) -> dict:
        return {k: getattr(self, k) for k in Terms.model_fields}


class QuoteIn(Terms):
    taken_on: Optional[date] = None
    months: int = Field(ge=1, le=600)


class QuoteOut(BaseModel):
    due_on: date
    interest_a_month: Decimal
    interest: Decimal
    total: Decimal


class LoanIn(Terms):
    lender_name: str = Field(min_length=2, max_length=120)
    taken_on: date
    method: Method = "cash"
    source: Source = "relative"
    gold_grams: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=10, decimal_places=3
    )
    reference: Optional[str] = Field(default=None, max_length=80)
    note: Optional[str] = Field(default=None, max_length=300)


class RepaymentIn(BaseModel):
    paid_on: date
    principal: Decimal = _amount(default=Decimal(0), ge=0)
    interest: Decimal = _amount(default=Decimal(0), ge=0)
    method: Method = "cash"
    note: Optional[str] = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def something_paid(self):
        if self.principal + self.interest <= 0:
            raise ValueError("Give the amount paid back, the interest, or both")
        return self


class UseIn(BaseModel):
    used_on: date
    area: Area
    amount: Decimal = _amount(gt=0)
    note: Optional[str] = Field(default=None, max_length=300)


class VoidIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


class RepaymentOut(RepaymentIn):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    loan_id: UUID
    expense_id: Optional[UUID] = None
    created_at: datetime


class UseOut(UseIn):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    loan_id: UUID
    created_at: datetime


class LoanOut(LoanIn):
    id: UUID
    created_at: datetime
    voided_at: Optional[datetime] = None
    void_reason: Optional[str] = None
    repaid: Decimal
    interest_paid: Decimal
    owed: Decimal  # principal still to be paid back
    as_of: date
    interest_due: Decimal  # below zero: paid in advance
    total_due: Decimal
    interest_a_month: Decimal
    due_on: Optional[date] = None
    interest_for_term: Optional[Decimal] = None
    total_for_term: Optional[Decimal] = None
    repayments: List[RepaymentOut]
    used: Decimal  # marked as spent, see /{loan_id}/uses
    unused: Decimal
    used_by_area: Dict[str, Decimal]
    uses: List[UseOut]


@router.get("", response_model=List[LoanOut])
def list_loans(
    include_voided: bool = False,
    as_of: Optional[date] = None,
    _: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """Every loan with what has been paid back and what is still owed. Interest due is
    counted up to `as_of` (today by default; give a later day to see what it will be).
    """
    return svc.list_loans(db, include_voided, as_of)


@router.post("/quote", response_model=QuoteOut)
def quote(body: QuoteIn, _: User = Depends(require(READ))):
    """What a loan on these terms would cost if all held for `months`. Saves nothing."""
    return svc.quote(body)


@router.post("", response_model=LoanOut, status_code=201)
def borrow(
    body: LoanIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    return svc.borrow(db, body, user.id)


@router.put("/{loan_id}", response_model=LoanOut)
def update_loan(
    loan_id: UUID,
    body: LoanIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Correct a loan typed wrong: send all of it again. Repayments already recorded
    stay, so the amount cannot go below what has been paid back."""
    return svc.update(db, loan_id, body, user.id)


@router.post("/{loan_id}/repayments", response_model=LoanOut, status_code=201)
def repay(
    loan_id: UUID,
    body: RepaymentIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Money given back. `interest` is also written as an expense."""
    return svc.repay(db, loan_id, body, user.id)


@router.post("/{loan_id}/uses", response_model=LoanOut, status_code=201)
def add_use(
    loan_id: UUID,
    body: UseIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Say where part of this loan went. Only a note on the loan: no expense and no
    ledger entry, so what was bought with the money is not counted twice."""
    return svc.add_use(db, loan_id, body, user.id)


@router.post("/{loan_id}/void", response_model=LoanOut)
def void_loan(
    loan_id: UUID,
    body: VoidIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    return svc.void_loan(db, loan_id, body.reason, user.id)


@router.post("/repayments/{repayment_id}/void", response_model=LoanOut)
def void_repayment(
    repayment_id: UUID,
    body: VoidIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    return svc.void_repayment(db, repayment_id, body.reason, user.id)


@router.post("/uses/{use_id}/void", response_model=LoanOut)
def void_use(
    use_id: UUID,
    body: VoidIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    return svc.void_use(db, use_id, body.reason, user.id)
