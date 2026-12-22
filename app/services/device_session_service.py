"""
Staying signed in. A login also gets a refresh token, "<session id>.<secret>",
which buys a new 60-minute access token without the password.

- It changes on every use. The next secret is derived from the present one, so
  two calls with the same token (two threads, a lost reply) get the same answer.
- A token two steps old means somebody copied it: the whole session is ended.
- It dies after 30 days unused or 180 days in all, on sign out, and whenever the
  user's password, role or on/off status changes (token_version).
"""

import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.security import SECRET_KEY
from app.models.device_session import DeviceSession
from app.models.user import User
from app.services.profit_service import india_today

logger = logging.getLogger(__name__)

IDLE = timedelta(days=30)
LIFETIME = timedelta(days=180)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _next(secret: str) -> str:
    return hmac.new(SECRET_KEY.encode(), secret.encode(), hashlib.sha256).hexdigest()


def _signed_out() -> HTTPException:
    return HTTPException(401, "Session expired, sign in again")


def start(db: Session, user: User) -> str:
    """A new signed-in device; returns its refresh token."""
    now = datetime.now(timezone.utc)
    db.query(DeviceSession).filter(
        DeviceSession.user_id == user.id, DeviceSession.used_at < now - IDLE
    ).delete()
    secret = secrets.token_hex(32)
    row = DeviceSession(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash=_hash(secret),
        token_version=user.token_version or 0,
    )
    db.add(row)
    db.commit()
    return f"{row.id}.{secret}"


def _find(db: Session, token: str) -> Tuple[Optional[DeviceSession], str]:
    session_id, _, secret = token.partition(".")
    try:
        key = uuid.UUID(session_id)
    except ValueError:
        return None, secret
    row = db.query(DeviceSession).filter_by(id=key).with_for_update().first()
    return row, secret


def _end(db: Session, row: DeviceSession) -> None:
    db.delete(row)
    db.commit()


def renew(db: Session, token: str) -> Tuple[User, str]:
    """(the user, the refresh token to keep from now on)."""
    row, secret = _find(db, token)
    if not row:
        raise _signed_out()
    given, following = _hash(secret), _next(secret)
    current = hmac.compare_digest(given, row.token_hash)
    repeat = bool(row.previous_hash) and hmac.compare_digest(given, row.previous_hash)
    if not current and not repeat:
        logger.warning("An old refresh token was reused; session %s ended", row.id)
        _end(db, row)
        raise _signed_out()
    now = datetime.now(timezone.utc)
    user = db.get(User, row.user_id)
    if (
        now - row.used_at > IDLE
        or now - row.created_at > LIFETIME
        or not user.is_active
        or (user.last_working_date and user.last_working_date < india_today())
        or row.token_version != (user.token_version or 0)
    ):
        _end(db, row)
        raise _signed_out()
    if current:
        row.previous_hash, row.token_hash = row.token_hash, _hash(following)
    row.used_at = now
    db.commit()
    return user, f"{row.id}.{following}"


def end(db: Session, token: str) -> None:
    """Sign out: the token stops working. An unknown one is simply ignored."""
    row, secret = _find(db, token)
    if row and _hash(secret) in (row.token_hash, row.previous_hash):
        _end(db, row)


def list_for_user(db: Session, user: User) -> list[dict]:
    """Active device sessions for `user`, newest-used first."""
    now = datetime.now(timezone.utc)
    rows = (
        db.query(DeviceSession)
        .filter(
            DeviceSession.user_id == user.id,
            DeviceSession.token_version == (user.token_version or 0),
        )
        .order_by(DeviceSession.used_at.desc())
        .all()
    )
    out = []
    for r in rows:
        if now - r.used_at > IDLE or now - r.created_at > LIFETIME:
            continue
        expires_at = min(r.used_at + IDLE, r.created_at + LIFETIME)
        out.append(
            {
                "id": str(r.id),
                "created_at": r.created_at.isoformat(),
                "used_at": r.used_at.isoformat(),
                "expires_at": expires_at.isoformat(),
            }
        )
    return out


def revoke_one(db: Session, user: User, session_id: uuid.UUID) -> bool:
    """Revoke one device session belonging to `user`. Returns False if not found."""
    row = (
        db.query(DeviceSession)
        .filter(DeviceSession.id == session_id, DeviceSession.user_id == user.id)
        .first()
    )
    if not row:
        return False
    db.delete(row)
    db.commit()
    return True


def revoke_all(db: Session, user: User) -> int:
    """Revoke all device sessions and bump token_version so active JWTs expire immediately."""
    count = (
        db.query(DeviceSession)
        .filter(DeviceSession.user_id == user.id)
        .delete(synchronize_session=False)
    )
    user.token_version = (user.token_version or 0) + 1
    db.commit()
    return int(count or 0)
