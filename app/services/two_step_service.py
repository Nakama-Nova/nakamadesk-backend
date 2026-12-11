"""
Two-step sign-in for the team: a 6-digit code from an authenticator app (TOTP,
RFC 6238: Google Authenticator, Microsoft Authenticator and the rest) on top of the
password. It is asked only when signing in with the password, so a device that stays
signed in is not asked again.

Each person switches it on for themselves. A lost phone: one of the recovery codes
works once, or the owner turns it off for them (`python -m app.cli two-step-off NAME`
when the owner is the one locked out).
"""

import base64
import hashlib
import hmac
import logging
import secrets
import struct
import time
from datetime import datetime, timezone
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken
from reportlab.graphics.barcode import qr
from sqlalchemy.orm import Session

from app.core import security
from app.models.user import User
from app.services import audit

logger = logging.getLogger(__name__)

ISSUER = "Vriksha Studios"
STEP_SECONDS = 30
RECOVERY_CODES = 8
CODE_NEEDED = "Enter the code from your authenticator app"
CODE_WRONG = "That code is wrong. Check your authenticator app and try again."


def _cipher() -> Fernet:
    # ponytail: tied to SECRET_KEY; if that ever changes, use two-step-off and set up again
    digest = hashlib.sha256(f"two-step:{security.SECRET_KEY}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _secret(user: User) -> str:
    try:
        return _cipher().decrypt((user.totp_secret or "").encode()).decode()
    except InvalidToken:
        logger.error("The two-step key of user %s cannot be read", user.id)
        return ""


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret)
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    at = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[at : at + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def _matching_step(user: User, code: str):
    """The time step this code belongs to (one either side for a slow clock), or None.
    A step already used is refused, so a code works once."""
    secret = _secret(user)
    if not secret:
        return None
    now = int(time.time()) // STEP_SECONDS
    for step in (now, now - 1, now + 1):
        if step > (user.totp_last_step or 0) and hmac.compare_digest(
            code_at(secret, step), code
        ):
            return step
    return None


def _recovery_hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _clean(code: str) -> str:
    return code.strip().replace(" ", "").replace("-", "").lower()


def check(db: Session, user: User, code: str) -> bool:
    """True for a right authenticator code or an unused recovery code (used up here)."""
    code = _clean(code)
    if not code.isascii():
        return False
    step = _matching_step(user, code)
    if step is not None:
        user.totp_last_step = step
        db.commit()
        return True
    left = (user.totp_recovery or "").split()
    hashed = _recovery_hash(code)
    if hashed in left:
        left.remove(hashed)
        user.totp_recovery = " ".join(left)
        audit.record(db, user.id, "users", user.id, "TWO_STEP_RECOVERY_CODE")
        db.commit()
        return True
    return False


def start(db: Session, user: User) -> dict:
    """A new key to put into the authenticator app. Nothing changes at sign-in until
    `enable` proves the app has it."""
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    user.totp_secret = _cipher().encrypt(secret.encode()).decode()
    db.commit()
    url = (
        f"otpauth://totp/{quote(ISSUER)}:{quote(user.username)}"
        f"?secret={secret}&issuer={quote(ISSUER)}"
    )
    picture = qr.QrCodeWidget(url).qr
    picture.make()
    size = picture.getModuleCount()
    rows = [
        "".join("1" if picture.isDark(r, c) else "0" for c in range(size))
        for r in range(size)
    ]
    return {"secret": secret, "otpauth_url": url, "qr": rows}


def enable(db: Session, user: User, code: str):
    """Switch it on. Returns the recovery codes (shown this once), or None for a wrong code."""
    step = _matching_step(user, _clean(code))
    if step is None:
        return None
    codes = [secrets.token_hex(5) for _ in range(RECOVERY_CODES)]
    user.totp_recovery = " ".join(_recovery_hash(c) for c in codes)
    user.totp_last_step = step
    user.totp_enabled_at = datetime.now(timezone.utc)
    audit.record(db, user.id, "users", user.id, "TWO_STEP_ON")
    db.commit()
    return [f"{c[:5]}-{c[5:]}" for c in codes]


def disable(db: Session, user: User, actor_id) -> None:
    user.totp_secret = user.totp_recovery = None
    user.totp_enabled_at = user.totp_last_step = None
    audit.record(db, actor_id, "users", user.id, "TWO_STEP_OFF")
    db.commit()
