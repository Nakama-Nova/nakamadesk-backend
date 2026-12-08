"""The owner's Razorpay settings. The customer's side is in app/api/public.py."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import require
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
