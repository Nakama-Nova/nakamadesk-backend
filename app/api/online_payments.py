"""
The owner's Razorpay settings, and taking a payment at the counter. The website
customer's side is in app/api/public.py.
"""

from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import Access, require, require_place
from app.models.user import User
from app.services import razorpay_service

router = APIRouter(prefix="/online-payments", tags=["Online payments"])


class GatewayIn(BaseModel):
    """Only what is sent changes. Secrets can be set, never read back."""

    enabled: Optional[bool] = None
    key_id: Optional[str] = Field(
        default=None, max_length=64, pattern=r"^\s*(rzp_(test|live)_[A-Za-z0-9]+)?\s*$"
    )
    key_secret: Optional[str] = Field(default=None, max_length=128)
    webhook_secret: Optional[str] = Field(default=None, max_length=128)


class GatewayOut(BaseModel):
    enabled: bool
    key_id: Optional[str]
    has_key_secret: bool
    has_webhook_secret: bool
    test_mode: bool
    webhook_url: str


@router.get("/settings", response_model=GatewayOut)
def read(
    db: Session = Depends(get_db),
    user: User = Depends(require("sales:online_payments:manage")),
):
    return razorpay_service.get_settings(db)


@router.put("/settings", response_model=GatewayOut)
def save(
    body: GatewayIn,
    db: Session = Depends(get_db),
    user: User = Depends(require("sales:online_payments:manage")),
):
    try:
        view = razorpay_service.save_settings(db, body.model_dump(exclude_unset=True))
    except HTTPException:
        db.rollback()  # a refused save leaves nothing half changed
        raise
    db.commit()
    return view


class CounterStart(BaseModel):
    amount: Decimal = Field(ge=1, max_digits=12, decimal_places=2)


class CounterPayment(BaseModel):
    id: UUID
    url: Optional[str]  # what the buyer scans; empty once paid or cancelled
    amount: Decimal
    paid: bool
    payment_id: Optional[str]


class Available(BaseModel):
    enabled: bool


@router.get("/available", response_model=Available)
def available(
    db: Session = Depends(get_db),
    acc: Access = Depends(require_place("sales:sale:create")),
):
    """Whether the till should offer Razorpay."""
    return {"enabled": razorpay_service.get_settings(db)["enabled"]}


@router.post("/counter", response_model=CounterPayment)
def counter_start(
    body: CounterStart,
    db: Session = Depends(get_db),
    acc: Access = Depends(require_place("sales:sale:create")),
):
    return razorpay_service.counter_start(db, body.amount, acc.user.id)


@router.get("/counter/{attempt_id}", response_model=CounterPayment)
def counter_status(
    attempt_id: UUID,
    db: Session = Depends(get_db),
    acc: Access = Depends(require_place("sales:sale:create")),
):
    return razorpay_service.counter_status(db, attempt_id)


@router.post("/counter/{attempt_id}/cancel", response_model=CounterPayment)
def counter_cancel(
    attempt_id: UUID,
    db: Session = Depends(get_db),
    acc: Access = Depends(require_place("sales:sale:create")),
):
    return razorpay_service.counter_cancel(db, attempt_id)
