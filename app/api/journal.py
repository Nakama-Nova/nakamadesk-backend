"""Staff side of the website's Journal. Managers write; the owner publishes."""

from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import require
from app.models.user import User
from app.schemas.journal import (
    JournalContentIn,
    JournalPostOut,
    JournalRow,
    JournalSaveIn,
)
from app.services import journal_service as journal

router = APIRouter(prefix="/site/journal", tags=["Journal"])

WRITE = "site:journal:write"


@router.get("", response_model=List[JournalRow])
def list_posts(user: User = Depends(require(WRITE)), db: Session = Depends(get_db)):
    """Every post, the most recently changed first."""
    return journal.list_rows(db, user)


@router.post("", response_model=JournalPostOut, status_code=201)
def create_post(
    body: JournalContentIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    return journal.to_out(db, user, journal.create(db, user, body))


@router.get("/{post_id}", response_model=JournalPostOut)
def read_post(
    post_id: UUID,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    return journal.to_out(db, user, journal.get(db, post_id))


@router.put("/{post_id}", response_model=JournalPostOut)
def save_post(
    post_id: UUID,
    body: JournalSaveIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Save the draft. What the public sees does not change until it is published."""
    return journal.to_out(db, user, journal.save(db, user, post_id, body, body.version))


@router.delete("/{post_id}", status_code=204)
def delete_post(
    post_id: UUID,
    version: int = Query(...),
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    journal.remove(db, user, post_id, version)
