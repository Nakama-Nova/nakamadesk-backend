"""
The owner's Meta WhatsApp Cloud API settings. The public customer webhook
is in app/api/public.py.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import require
from app.models.user import User
from app.services import whatsapp_bot_service

router = APIRouter(prefix="/whatsapp-bot", tags=["WhatsApp bot"])


class WhatsAppIn(BaseModel):
    """Only what is sent changes. Secrets can be set, never read back."""

    enabled: Optional[bool] = None
    phone_number_id: Optional[str] = Field(default=None, max_length=64)
    verify_token: Optional[str] = Field(default=None, max_length=128)
    access_token: Optional[str] = Field(default=None, max_length=512)
    app_secret: Optional[str] = Field(default=None, max_length=128)


class WhatsAppOut(BaseModel):
    enabled: bool
    phone_number_id: Optional[str]
    verify_token: Optional[str]
    has_access_token: bool
    has_app_secret: bool
    using_env_fallback: bool
    webhook_url: str


@router.get("/settings", response_model=WhatsAppOut)
def read(
    db: Session = Depends(get_db),
    user: User = Depends(require("sales:online_payments:manage")),
):
    return whatsapp_bot_service.get_settings(db)


@router.put("/settings", response_model=WhatsAppOut)
def save(
    body: WhatsAppIn,
    db: Session = Depends(get_db),
    user: User = Depends(require("sales:online_payments:manage")),
):
    try:
        view = whatsapp_bot_service.save_settings(
            db, body.model_dump(exclude_unset=True)
        )
    except HTTPException:
        db.rollback()
        raise
    db.commit()
    return view
