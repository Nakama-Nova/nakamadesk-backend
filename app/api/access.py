"""Readers (scanners at a place) and the scan they post. A reader is not a person: it signs
every scan with its own token (header X-Reader-Token), which is shown once when the reader
is made and can be switched off. Managing readers and reading the log needs
access:reader:manage (the owner, by default)."""

from datetime import datetime
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.deps import get_db, get_uow
from app.iam.service import require
from app.models.access import AccessEvent, AccessReader
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.services import access_service

router = APIRouter(prefix="/access", tags=["Access"])


class ReaderIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    plant_unit_id: UUID


class ReaderOut(BaseModel):
    id: UUID
    name: str
    plant_unit_id: UUID
    is_active: bool
    last_seen_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class ReaderMade(ReaderOut):
    token: str  # shown once


class ScanIn(BaseModel):
    kind: Literal["qr", "rfid"]
    credential: str = Field(
        min_length=1, max_length=200
    )  # the QR text, or the chip number


class ScanOut(BaseModel):
    # marked, already_marked, unknown, revoked, inactive
    result: str
    name: Optional[str] = None


class EventOut(BaseModel):
    id: UUID
    reader_id: UUID
    user_id: Optional[UUID] = None
    kind: str
    result: str
    at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


@router.post("/scan", response_model=ScanOut)
def scan(
    body: ScanIn,
    x_reader_token: Optional[str] = Header(default=None),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """What a reader posts when someone presents a card. Marks the person present at the
    reader's place for today. Always 200 for a card the server does not accept: read
    `result`. 401 only for a reader that is unknown or switched off."""
    reader = access_service.reader_for_token(uow.session, x_reader_token)
    if reader is None:
        raise HTTPException(status_code=401, detail="Unknown reader")
    return access_service.scan(uow, reader, body.kind, body.credential)


@router.post("/readers", response_model=ReaderMade, status_code=201)
def create_reader(
    body: ReaderIn,
    _: User = Depends(require("access:reader:manage")),
    db: Session = Depends(get_db),
):
    reader, token = access_service.create_reader(
        db, body.name.strip(), body.plant_unit_id
    )
    return ReaderMade(**ReaderOut.model_validate(reader).model_dump(), token=token)


@router.get("/readers", response_model=List[ReaderOut])
def list_readers(
    _: User = Depends(require("access:reader:manage")), db: Session = Depends(get_db)
):
    return db.query(AccessReader).order_by(AccessReader.name).all()


@router.post("/readers/{reader_id}/switch", response_model=ReaderOut)
def switch_reader(
    reader_id: UUID,
    on: bool = Query(),
    _: User = Depends(require("access:reader:manage")),
    db: Session = Depends(get_db),
):
    """Switch a reader off (a lost or stolen one) or back on. Its token stops working at once."""
    reader = db.get(AccessReader, reader_id)
    if not reader:
        raise HTTPException(status_code=404, detail="Reader not found")
    reader.is_active = on
    db.commit()
    return reader


@router.get("/events", response_model=List[EventOut])
def events(
    result: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    _: User = Depends(require("access:reader:manage")),
    db: Session = Depends(get_db),
):
    """The scan log, newest first."""
    q = db.query(AccessEvent)
    if result:
        q = q.filter(AccessEvent.result == result)
    return q.order_by(AccessEvent.at.desc()).limit(limit).offset(offset).all()
