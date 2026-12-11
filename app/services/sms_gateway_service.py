"""
Text messages through the SMS company the shop signed up with (docs/SMS.md). The owner
saves its details from the desktop app; the key is stored encrypted and never sent back.

The company's "send SMS" web address is saved with placeholders, so any gateway that
sends on a GET request works without code of its own.

ponytail: GET only. Add POST/JSON when a chosen company offers nothing else.
"""

import logging
import urllib.request
from typing import Optional
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.sms_gateway import SmsGateway
from app.services.razorpay_service import _open, _seal

logger = logging.getLogger(__name__)

TEXT_FIELDS = ("api_url", "sender_id", "entity_id", "template_id", "otp_template")


class SmsFailed(RuntimeError):
    """The SMS company did not take the message. The text never holds the key."""


def _view(row: Optional[SmsGateway]) -> dict:
    return {
        "enabled": bool(row and row.enabled),
        "has_api_key": bool(row and _open(row.api_secret_enc)),
        **{f: (getattr(row, f) if row else None) for f in TEXT_FIELDS},
    }


def get_settings(db: Session) -> dict:
    return _view(db.get(SmsGateway, 1))


def save_settings(db: Session, values: dict) -> dict:
    """Only what is sent changes; a blank key keeps the saved one."""
    row = db.get(SmsGateway, 1)
    if not row:
        row = SmsGateway(id=1, enabled=False)
        db.add(row)
    for field in TEXT_FIELDS:
        if values.get(field) is not None:
            setattr(row, field, values[field].strip() or None)
    secret = (values.get("api_secret") or "").strip()
    if secret:
        row.api_secret_enc = _seal(secret)
    if values.get("enabled") is not None:
        row.enabled = values["enabled"]

    url = row.api_url or ""
    if url and (
        not url.startswith("https://")
        or any(c.isspace() for c in url)
        or not all(p in url for p in ("{phone}", "{message}", "{key}"))
    ):
        raise HTTPException(
            422,
            "The web address must start with https:// and contain {phone}, {message} "
            "and {key}",
        )
    if row.otp_template and "{code}" not in row.otp_template:
        raise HTTPException(422, "The message must contain {code}")
    if row.enabled and not (url and row.otp_template and _open(row.api_secret_enc)):
        raise HTTPException(
            422, "To send SMS, save the web address, the API key and the message"
        )
    db.flush()
    return _view(row)


def active(db: Session) -> Optional[SmsGateway]:
    """The saved gateway when it is switched on and usable, else None."""
    row = db.get(SmsGateway, 1)
    return row if row and row.enabled and _open(row.api_secret_enc) else None


def otp_message(row: SmsGateway, code: str) -> str:
    return row.otp_template.replace("{code}", code)


def send(row: SmsGateway, to: str, message: str) -> str:
    """Send to `to` (+91...). Returns the company's reply. Raises SmsFailed."""
    key = _open(row.api_secret_enc)
    url = row.api_url
    for name, value in {
        "phone": to.lstrip("+"),
        "message": message,
        "key": key,
        "sender": row.sender_id,
        "entity_id": row.entity_id,
        "template_id": row.template_id,
    }.items():
        url = url.replace("{" + name + "}", quote(value or "", safe=""))
    try:
        # urllib, not httpx: httpx writes the whole address (key and code) to the log
        with urllib.request.urlopen(url, timeout=10) as reply:
            body = reply.read(500).decode(errors="replace")
    except Exception as e:
        status = getattr(e, "code", None)
        reason = f"HTTP {status}" if status else type(e).__name__
        logger.warning("SMS gateway: %s", reason)
        raise SmsFailed(reason) from None
    return body.replace(key, "***")
