"""The QR on a staff ID card: a random code, kept only as a hash.

Issuing again replaces the code, so a lost card dies the moment a new one is printed.
The code is shown once, when issued; it is what the QR carries.
"""

import hashlib
import secrets

from sqlalchemy.orm import Session

from app.models.user import User

PREFIX = "nkm1."  # so a scanner can tell a Nakama card from any other QR


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def issue(db: Session, user: User) -> str:
    code = PREFIX + secrets.token_urlsafe(24)
    user.card_hash = _hash(code)
    db.commit()
    return code


def revoke(db: Session, user: User) -> None:
    user.card_hash = None
    db.commit()


def find(db: Session, code: str):
    """The active person this card belongs to, or None."""
    if not code.startswith(PREFIX):
        return None
    return (
        db.query(User)
        .filter(User.card_hash == _hash(code), User.is_active.is_(True))
        .first()
    )
