"""Readers and what happens when one scans a card.

A reader (a scanner at a place) posts a QR code or chip number with its own token. The server
works out who it is, marks them present at the reader's place for today, and logs the scan.
Door opening is not here yet: every scan is attendance. The answer says what happened in
words a reader's light can show (marked / already marked / not recognised ...).
"""

import hashlib
import secrets
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.access import AccessEvent, AccessReader
from app.models.plant_unit import PlantUnit
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.attendance import AttendanceCreate
from app.services import plant_unit_service, staff_card_service, wage_service
from app.services.profit_service import india_today
from app.services.workforce_service import mark_attendance

TOKEN_PREFIX = "nkr1."


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_reader(db: Session, name: str, plant_unit_id) -> tuple:
    """(reader, token). The token is shown once; only its hash is kept."""
    unit = db.get(PlantUnit, plant_unit_id)
    if not unit or not unit.is_active:
        raise HTTPException(status_code=422, detail="Choose a place that is in use")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    reader = AccessReader(name=name, plant_unit_id=unit.id, token_hash=_hash(token))
    db.add(reader)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="A reader with that name exists"
        ) from None
    return reader, token


def reader_for_token(db: Session, token: Optional[str]) -> Optional[AccessReader]:
    if not token or not token.startswith(TOKEN_PREFIX):
        return None
    reader = (
        db.query(AccessReader).filter(AccessReader.token_hash == _hash(token)).first()
    )
    return reader if reader and reader.is_active else None


def _log(db: Session, reader, kind, result, user=None, cred=None) -> None:
    db.add(
        AccessEvent(
            reader_id=reader.id,
            user_id=user.id if user else None,
            credential_id=cred.id if cred else None,
            kind=kind,
            result=result,
        )
    )
    reader.last_seen_at = datetime.now(timezone.utc)
    db.commit()


def scan(uow: AbstractUnitOfWork, reader: AccessReader, kind: str, secret: str) -> dict:
    """Handle one scan. Returns {"result", "name"}; never raises for a bad card."""
    db = uow.session
    cred = staff_card_service.lookup(db, kind, secret.strip())
    if cred is None:
        _log(db, reader, kind, "unknown")
        return {"result": "unknown", "name": None}
    person = db.get(User, cred.user_id)
    if cred.revoked_at is not None:
        _log(db, reader, kind, "revoked", person, cred)
        return {"result": "revoked", "name": None}
    if not person or not person.is_active:
        _log(db, reader, kind, "inactive", person, cred)
        return {"result": "inactive", "name": None}

    unit = db.get(PlantUnit, reader.plant_unit_id)
    where = plant_unit_service.Location(
        unit.latitude, unit.longitude, 0.0, unit.id, plant_unit_service.ON_SITE
    )
    today = india_today()
    wage_service.refresh_current(db, person, today)
    create = AttendanceCreate(
        user_id=person.id,
        date=today,
        status="present",
        daily_wage=wage_service.daily_rate_for(db, person, today),
    )
    name = person.full_name or person.username
    try:
        mark_attendance(
            uow, create, person.id, where
        )  # the reader stands for the person
    except HTTPException as e:
        if e.status_code != 400:  # "already recorded for this date"
            raise
        db.rollback()
        _log(db, reader, kind, "already_marked", person, cred)
        return {"result": "already_marked", "name": name}
    _log(db, reader, kind, "marked", person, cred)
    return {"result": "marked", "name": name}
