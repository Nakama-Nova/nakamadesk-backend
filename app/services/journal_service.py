"""
Journal posts. Saving only ever writes the draft; what the public sees changes only through
publishing. Every change locks the row and quotes the version the person saw, so nobody
approves or overwrites text they have not read.
"""

from typing import List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.iam import service as iam
from app.models.journal import JournalPhoto, JournalPost
from app.models.user import User
from app.schemas.journal import (
    JournalContentIn,
    JournalPhotoOut,
    JournalPostOut,
    JournalRow,
)
from app.services import audit, media_service

CHANGED = "This post changed since you opened it. Open it again."


def can_publish(db: Session, user: User) -> bool:
    return iam.allowed(db, user, "site:journal:publish")


def require_edit(db: Session, user: User, post: JournalPost) -> None:
    if post.author_id != user.id and not can_publish(db, user):
        raise HTTPException(status_code=403, detail="This is someone else's post")


def get(db: Session, post_id: UUID) -> JournalPost:
    post = db.get(JournalPost, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return post


def get_locked(db: Session, post_id: UUID, version: Optional[int]) -> JournalPost:
    post = (
        db.query(JournalPost)
        .filter(JournalPost.id == post_id)
        .with_for_update()
        .populate_existing()
        .first()
    )
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    if version is not None and post.version != version:
        raise HTTPException(status_code=409, detail=CHANGED)
    return post


def photos_of(db: Session, post_id: UUID) -> List[JournalPhoto]:
    return (
        db.query(JournalPhoto)
        .filter(JournalPhoto.post_id == post_id)
        .order_by(JournalPhoto.created_at, JournalPhoto.id)
        .all()
    )


def photo_out(p: JournalPhoto) -> JournalPhotoOut:
    return JournalPhotoOut(id=p.id, url=media_service.url(p.storage_key), alt=p.alt)


def to_out(db: Session, user: User, post: JournalPost) -> JournalPostOut:
    publisher = can_publish(db, user)
    mine = post.author_id == user.id
    return JournalPostOut(
        id=post.id,
        slug=post.slug,
        live=post.live,
        draft=post.draft,
        draft_state=post.draft_state,
        review_note=post.review_note,
        version=post.version,
        published_on=post.published_on,
        mine=mine,
        can_edit=mine or publisher,
        can_publish=publisher,
        photos=[photo_out(p) for p in photos_of(db, post.id)],
    )


def _status(post: JournalPost) -> str:
    if post.live is not None:
        if post.draft is None:
            return "live"
        return (
            "live_with_changes" if post.draft_state == "editing" else post.draft_state
        )
    return post.draft_state or "editing"


def list_rows(db: Session, user: User) -> List[JournalRow]:
    posts = db.query(JournalPost).order_by(JournalPost.updated_at.desc()).limit(500)
    return [
        JournalRow(
            id=p.id,
            title=(p.draft or p.live or {}).get("title", ""),
            status=_status(p),
            version=p.version,
            mine=p.author_id == user.id,
            updated_at=p.updated_at,
        )
        for p in posts
    ]


def _content(data: JournalContentIn) -> dict:
    return data.model_dump(mode="json", exclude={"version"})


def note(db: Session, user: User, post: JournalPost, action: str) -> None:
    """One change: raise the version and write the audit line (the caller commits)."""
    post.version = (post.version or 0) + 1
    audit.record(
        db,
        user.id,
        "journal_posts",
        post.id,
        action,
        new={"version": post.version, "draft": post.draft, "live": post.live},
    )


def create(db: Session, user: User, data: JournalContentIn) -> JournalPost:
    post = JournalPost(
        author_id=user.id, draft=_content(data), draft_state="editing", version=0
    )
    db.add(post)
    db.flush()
    note(db, user, post, "create")
    db.commit()
    return post


def save(
    db: Session, user: User, post_id: UUID, data: JournalContentIn, version: int
) -> JournalPost:
    post = get_locked(db, post_id, version)
    require_edit(db, user, post)
    post.draft = _content(data)
    post.draft_state = "editing"
    post.review_note = None
    note(db, user, post, "update")
    db.commit()
    return post


def remove(db: Session, user: User, post_id: UUID, version: int) -> None:
    post = get_locked(db, post_id, version)
    require_edit(db, user, post)
    if post.published_on and not can_publish(db, user):
        raise HTTPException(
            status_code=403, detail="Only the owner can delete a published post"
        )
    note(db, user, post, "delete")
    db.delete(post)
    db.commit()
