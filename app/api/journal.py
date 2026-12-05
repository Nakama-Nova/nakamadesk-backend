"""Staff side of the website's Journal. Managers write; the owner publishes."""

from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import require
from app.models.user import User
from app.schemas.journal import (
    JournalContentIn,
    JournalPhotoOut,
    JournalPostOut,
    JournalRow,
    JournalSaveIn,
    ReturnIn,
    VersionIn,
)
from app.services import journal_service as journal
from app.services import media_service
from app.services.object_store import S3Store, get_store_or_none

router = APIRouter(prefix="/site/journal", tags=["Journal"])

WRITE = "site:journal:write"
PUBLISH = "site:journal:publish"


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
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    journal.remove(db, user, post_id, version, store)


@router.post("/{post_id}/photos", response_model=JournalPhotoOut, status_code=201)
def upload_photo(  # not async: DB, Pillow and storage calls all block
    post_id: UUID,
    file: UploadFile = File(...),
    alt: Optional[str] = Form(None, max_length=200),
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """A photo (JPG, PNG or WebP, 10 MB) for the cover or the text."""
    data = file.file.read(media_service.max_read_size(file.content_type or ""))
    photo = journal.add_photo(
        db, user, post_id, file.content_type or "", data, alt, store
    )
    return journal.photo_out(photo)


@router.post("/{post_id}/submit", response_model=JournalPostOut)
def submit_post(
    post_id: UUID,
    body: VersionIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    """Send the draft to the owner for approval."""
    return journal.to_out(db, user, journal.submit(db, user, post_id, body.version))


@router.post("/{post_id}/publish", response_model=JournalPostOut)
def publish_post(
    post_id: UUID,
    body: VersionIn,
    user: User = Depends(require(PUBLISH)),
    db: Session = Depends(get_db),
):
    """Publish the draft, or approve the one a manager sent."""
    return journal.to_out(db, user, journal.publish(db, user, post_id, body.version))


@router.post("/{post_id}/return", response_model=JournalPostOut)
def return_post(
    post_id: UUID,
    body: ReturnIn,
    user: User = Depends(require(PUBLISH)),
    db: Session = Depends(get_db),
):
    """Send a submitted draft back with a note saying what to change."""
    post = journal.send_back(db, user, post_id, body.version, body.note)
    return journal.to_out(db, user, post)


@router.post("/{post_id}/unpublish", response_model=JournalPostOut)
def unpublish_post(
    post_id: UUID,
    body: VersionIn,
    user: User = Depends(require(PUBLISH)),
    db: Session = Depends(get_db),
):
    """Take a post off the website."""
    return journal.to_out(db, user, journal.unpublish(db, user, post_id, body.version))
