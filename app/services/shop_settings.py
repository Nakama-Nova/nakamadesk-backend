"""
The shop's own choices, filled in on forms instead of written into the code.

Each form is one group: what it may hold, who may save it, and the value used until
somebody saves one (the server's environment, or the number the code used to carry).
Secrets and server setup are not here; they stay in the environment.
"""

import re
from datetime import timedelta
from typing import Dict, List, NamedTuple, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.shop_setting import ShopSetting
from app.models.user import User
from app.services import audit, gst

QUOTATION_TERMS = [
    "An advance is taken to begin work; the balance is due on delivery.",
    "Prices are for the items and sizes listed. Changes are quoted separately.",
]
OFFER_TERMS = [
    "This offer is subject to a satisfactory probation period.",
    "Pay is given after taking back any advance, as recorded at each pay-out.",
    "Either side may end the employment by giving the notice period above.",
]


class Group(BaseModel):
    """A field left out is not touched; null or blank goes back to the built-in value."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def blank_is_unset(cls, v):
        return None if isinstance(v, str) and not v.strip() else v


def _lines(rows: Optional[List[str]]) -> Optional[List[str]]:
    if rows is None:
        return None
    rows = [r.strip() for r in rows if r.strip()]
    if any(len(r) > 300 for r in rows):
        raise ValueError("Keep each line under 300 letters")
    return rows


class Shop(Group):
    whatsapp: Optional[str] = Field(default=None, max_length=20)

    @field_validator("whatsapp")
    @classmethod
    def digits(cls, v):
        if v is None:
            return None
        n = re.sub(r"[\s+()-]", "", v)
        if not n.isdigit() or not 10 <= len(n) <= 15:
            raise ValueError("Enter the WhatsApp number with its country code")
        return "91" + n if len(n) == 10 else n


class TrustPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=200)


class Website(Group):
    delivery_pincodes: Optional[List[str]] = Field(default=None, max_length=2000)
    announcement_default: Optional[str] = Field(default=None, max_length=200)
    # the website has four places for them, each with its own drawing
    trust_points: Optional[List[TrustPoint]] = Field(
        default=None, min_length=4, max_length=4
    )

    @field_validator("delivery_pincodes")
    @classmethod
    def pincodes(cls, v):
        if v is None:
            return None
        v = [p.strip() for p in v if p.strip()]
        bad = [p for p in v if not re.fullmatch(r"[1-9]\d{1,5}", p)]
        if bad:
            raise ValueError(
                f"Not a pincode, or the first 2 to 5 digits of one: {', '.join(bad[:5])}"
            )
        return sorted(set(v))


class Policy(Group):
    report_within_hours: Optional[int] = Field(default=None, ge=1, le=720)
    refund_within_days: Optional[int] = Field(default=None, ge=1, le=90)
    # the privacy law's own limit is 90 days
    privacy_reply_days: Optional[int] = Field(default=None, ge=1, le=90)


class Payments(Group):
    upi_id: Optional[str] = Field(
        default=None, pattern=r"^[A-Za-z0-9._\-]{2,64}@[A-Za-z][A-Za-z0-9]{1,31}$"
    )
    upi_name: Optional[str] = Field(default=None, max_length=60)
    pay_phone: Optional[str] = Field(default=None, max_length=20)
    min_online_payment: Optional[int] = Field(default=None, ge=1, le=100000)


class Quotation(Group):
    valid_days: Optional[int] = Field(default=None, ge=1, le=365)
    terms: Optional[List[str]] = Field(default=None, max_length=10)

    _terms = field_validator("terms")(classmethod(lambda cls, v: _lines(v)))


class HrLetters(Group):
    offer_terms: Optional[List[str]] = Field(default=None, max_length=10)
    probation_months: Optional[int] = Field(default=None, ge=0, le=24)

    _terms = field_validator("offer_terms")(classmethod(lambda cls, v: _lines(v)))


class Alerts(Group):
    alert_email: Optional[EmailStr] = None
    order_emails_enabled: Optional[bool] = None
    sms_daily_limit: Optional[int] = Field(default=None, ge=0, le=100000)
    code_email_daily_limit: Optional[int] = Field(default=None, ge=0, le=100000)
    budget_warn_percent: Optional[int] = Field(default=None, ge=1, le=100)
    eway_between_states: Optional[int] = Field(default=None, ge=1, le=100000000)
    # {GST state code: rupees} for states with their own limit inside the state
    eway_state_limits: Optional[Dict[str, int]] = None
    whatsapp_notifications_enabled: Optional[bool] = None
    whatsapp_use_templates: Optional[bool] = None

    @field_validator("eway_state_limits")
    @classmethod
    def states(cls, v):
        if v is None:
            return None
        for code, rupees in v.items():
            if code not in gst.STATES or not 1 <= rupees <= 100000000:
                raise ValueError(f"Not a GST state code and an amount: {code}")
        return v


class Kind(NamedTuple):
    model: type
    action: str  # who may save it
    everyone_reads: bool  # the staff apps fill their forms from it


GROUPS = {
    "shop": Kind(Shop, "system:settings:manage", True),
    "website": Kind(Website, "site:content:manage", True),
    "policy": Kind(Policy, "system:settings:manage", True),
    "payments": Kind(Payments, "system:settings:manage", True),
    "quotation": Kind(Quotation, "letters:terms:write", True),
    "hr_letters": Kind(HrLetters, "system:settings:manage", False),
    "alerts": Kind(Alerts, "system:settings:manage", False),
}


def built_in(group: str) -> dict:
    """What applies until the form is saved. Read each time: the environment may differ."""
    if group == "shop":
        return {"whatsapp": None}
    if group == "website":
        return {
            "delivery_pincodes": list(settings.DELIVERY_PINCODES),
            "announcement_default": None,  # None: the website says its own line
            "trust_points": None,
        }
    if group == "policy":
        return {
            "report_within_hours": 48,
            "refund_within_days": 7,
            "privacy_reply_days": 30,
        }
    if group == "payments":
        return {
            "upi_id": settings.PAY_UPI_ID or None,
            "upi_name": settings.PAY_UPI_NAME,
            "pay_phone": settings.PAY_PHONE or None,
            "min_online_payment": 100,
        }
    if group == "quotation":
        return {"valid_days": 15, "terms": list(QUOTATION_TERMS)}
    if group == "hr_letters":
        return {"offer_terms": list(OFFER_TERMS), "probation_months": 3}
    return {
        "alert_email": settings.ALERT_EMAIL,
        "order_emails_enabled": settings.ORDER_EMAILS_ENABLED,
        "sms_daily_limit": settings.SMS_DAILY_LIMIT,
        "code_email_daily_limit": settings.CODE_EMAILS_DAILY_LIMIT,
        "budget_warn_percent": 80,
        "eway_between_states": 50000,
        "eway_state_limits": {
            k: int(float(v)) for k, v in settings.EWAY_STATE_LIMITS.items()
        },
        "whatsapp_notifications_enabled": True,
        "whatsapp_use_templates": settings.WHATSAPP_USE_TEMPLATES,
    }


def saved(db: Session, group: str) -> dict:
    row = db.get(ShopSetting, group)
    return dict(row.values) if row else {}


def values(db: Session, group: str) -> dict:
    """The values in force: what was saved, over the built-in ones."""
    return {**built_in(group), **saved(db, group)}


def value(db: Session, group: str, key: str):
    return values(db, group)[key]


def save(db: Session, user: User, group: str, body: Group) -> None:
    """Change only what was sent; None puts a value back to the built-in. The caller commits."""
    row = db.get(ShopSetting, group)
    if not row:
        row = ShopSetting(key=group, values={})
        db.add(row)
    old = dict(row.values)
    new = dict(old)
    for key, val in body.model_dump(mode="json", exclude_unset=True).items():
        if val is None:
            new.pop(key, None)
        else:
            new[key] = val
    row.values = new
    row.updated_by = user.id
    audit.record(db, user.id, "shop_settings", group, "update", old, new)


def policy_updated(db: Session) -> Optional[str]:
    """The day in India the policy numbers were last changed, or None."""
    row = db.get(ShopSetting, "policy")
    if not row or not row.updated_at:
        return None
    return (row.updated_at + timedelta(hours=5, minutes=30)).date().isoformat()
