"""The owner's SMS settings, and a test message to check them."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import require
from app.models.user import User
from app.services import sms_gateway_service, sms_service

router = APIRouter(prefix="/sms", tags=["SMS"])

MANAGE = "system:sms:manage"


class SmsIn(BaseModel):
    """Only what is sent changes. The key can be set, never read back."""

    enabled: Optional[bool] = None
    api_url: Optional[str] = Field(default=None, max_length=1000)
    # "secret" in the name keeps it out of the activity log
    api_secret: Optional[str] = Field(default=None, max_length=256)
    sender_id: Optional[str] = Field(
        default=None, max_length=11, pattern=r"^\s*[A-Za-z0-9]*\s*$"
    )
    entity_id: Optional[str] = Field(
        default=None, max_length=30, pattern=r"^\s*\d*\s*$"
    )
    template_id: Optional[str] = Field(
        default=None, max_length=30, pattern=r"^\s*\d*\s*$"
    )
    otp_template: Optional[str] = Field(default=None, max_length=300)


class SmsOut(BaseModel):
    enabled: bool
    has_api_key: bool
    api_url: Optional[str]
    sender_id: Optional[str]
    entity_id: Optional[str]
    template_id: Optional[str]
    otp_template: Optional[str]


class TestIn(BaseModel):
    phone: str = Field(max_length=20)


class TestOut(BaseModel):
    reply: str


@router.get("/settings", response_model=SmsOut)
def read(db: Session = Depends(get_db), user: User = Depends(require(MANAGE))):
    return sms_gateway_service.get_settings(db)


@router.put("/settings", response_model=SmsOut)
def save(
    body: SmsIn,
    db: Session = Depends(get_db),
    user: User = Depends(require(MANAGE)),
):
    try:
        view = sms_gateway_service.save_settings(
            db, body.model_dump(exclude_unset=True)
        )
    except HTTPException:
        db.rollback()  # a refused save leaves nothing half changed
        raise
    db.commit()
    return view


@router.post("/test", response_model=TestOut)
def send_test(
    body: TestIn,
    db: Session = Depends(get_db),
    user: User = Depends(require(MANAGE)),
):
    """Send the approved message, with the code 123456, to one number."""
    gateway = sms_gateway_service.active(db)
    if not gateway:
        raise HTTPException(409, "Save the settings and switch SMS on first")
    try:
        phone = sms_service.normalize_phone(body.phone)
    except ValueError:
        raise HTTPException(422, "Enter a mobile number") from None
    try:
        reply = sms_gateway_service.send(
            gateway, phone, sms_gateway_service.otp_message(gateway, "123456")
        )
    except sms_gateway_service.SmsFailed as e:
        raise HTTPException(502, f"The SMS company did not accept it ({e})") from None
    return {"reply": reply}
