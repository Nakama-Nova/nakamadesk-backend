"""Staff credentials: the QR on an ID card and the RFID chip in it.

A secret is kept only as a hash. The QR code (random, shown once when issued) and the chip
number (typed or tapped in once) both point at the same person; revoking one kills just
that one, so a lost card is cancelled the moment a new one is made.
"""

import hashlib
import re
import secrets
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.access import StaffCredential
from app.models.user import User

PREFIX = "nkm1."  # so a scanner can tell a Nakama card from any other QR
QR, RFID = "qr", "rfid"


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def normalise_uid(uid: str) -> str:
    """A chip number as readers print it ("04:A3:1F:9B", "04a31f9b") -> "04A31F9B"."""
    out = re.sub(r"[^0-9A-Fa-f]", "", uid or "").upper()
    if len(out) < 6 or len(out) > 40:
        raise ValueError("an RFID number is 6 to 40 hexadecimal digits")
    return out


def _now():
    return datetime.now(timezone.utc)


def _live(db: Session, user_id, kind: str):
    return db.query(StaffCredential).filter(
        StaffCredential.user_id == user_id,
        StaffCredential.kind == kind,
        StaffCredential.revoked_at.is_(None),
    )


def issue(db: Session, user: User) -> str:
    """A new QR code for this person; any older QR of theirs stops working."""
    code = PREFIX + secrets.token_urlsafe(24)
    for old in _live(db, user.id, QR):
        old.revoked_at = _now()
    db.add(StaffCredential(user_id=user.id, kind=QR, hash=_hash(code), label="card"))
    db.commit()
    return code


def revoke(db: Session, user: User) -> None:
    """Cancel this person's QR card (their chips are untouched)."""
    for old in _live(db, user.id, QR):
        old.revoked_at = _now()
    db.commit()


def register_rfid(db: Session, user: User, uid: str, label: Optional[str] = None):
    """Link a chip number to this person. A chip belongs to one person at a time: ValueError
    if it is live on someone else; a revoked chip can be given to a new person."""
    uid = normalise_uid(uid)
    existing = db.query(StaffCredential).filter(
        StaffCredential.kind == RFID, StaffCredential.hash == _hash(uid)
    )
    for row in existing:
        if row.revoked_at is None:
            raise ValueError("that card is already registered to someone")
        db.delete(row)  # the old revoked row would clash with the unique (kind, hash)
    db.flush()
    cred = StaffCredential(
        user_id=user.id,
        kind=RFID,
        hash=_hash(uid),
        label=label or f"chip ...{uid[-4:]}",
    )
    db.add(cred)
    db.commit()
    return cred


def revoke_credential(db: Session, cred: StaffCredential) -> None:
    cred.revoked_at = _now()
    db.commit()


def lookup(db: Session, kind: str, secret: str) -> Optional[StaffCredential]:
    """The credential row for this QR code or chip number (live or revoked), or None."""
    if kind == QR:
        if not secret.startswith(PREFIX):
            return None
        key = _hash(secret)
    else:
        try:
            key = _hash(normalise_uid(secret))
        except ValueError:
            return None
    return (
        db.query(StaffCredential)
        .filter(StaffCredential.kind == kind, StaffCredential.hash == key)
        .first()
    )


def find(db: Session, code: str):
    """The active person this QR card belongs to, or None."""
    cred = lookup(db, QR, code)
    if cred is None or cred.revoked_at is not None:
        return None
    user = db.get(User, cred.user_id)
    return user if user and user.is_active else None
