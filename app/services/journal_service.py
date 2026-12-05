"""
Journal posts. Saving only ever writes the draft; what the public sees changes only through
publishing. Every change locks the row and quotes the version the person saw, so nobody
approves or overwrites text they have not read.
"""

import re
import unicodedata
from typing import List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.iam import service as iam
from app.models.journal import JournalPhoto, JournalPost
from app.models.site_content import _now
from app.models.user import User
from app.schemas.journal import (
    JournalContentIn,
    JournalPhotoOut,
    JournalPostOut,
    JournalRow,
    PublicJournalCard,
    PublicJournalPost,
)
from app.services import audit, media_service
from app.services.object_store import S3Store
from app.services.site_service import today_india

CHANGED = "This post changed since you opened it. Open it again."
MAX_PHOTOS = 20
# the posts that are files in the website's own code; a database post must not hide behind one
RESERVED_SLUGS = {
    "care-for-carved-wood",
    "choosing-wood-for-furniture",
    "how-a-made-to-order-piece-comes-together",
}

# What the text may contain, judged by the characters any Markdown reader needs, so there is
# nothing to disagree about: a link is "](address)" or "<address>", a named reference needs
# "]:", and a picture starts "![" and must be exactly "![words](one of the post's photos)".
_TARGET = re.compile(r"\]\(\s*([^)\s]*)")
_PICTURE = re.compile(r"!\[[^\[\]`\\<]*\]\(([^()\s]+)\)")
_AUTOLINK = re.compile(r"<([A-Za-z][A-Za-z0-9+.-]{1,31}:[^<>\s]*|[^<>\s]+@[^<>\s]+)>")
_ENTITY = re.compile(r"&(#|\w+;)")  # "&#47;" would turn into "/" after the check
_SITE_PATH = re.compile(r"/(?![/\\])")  # one slash: not //host or /\host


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


def _refuse(detail: str):
    raise HTTPException(status_code=422, detail=detail)


def check_content(db: Session, post: JournalPost, content: dict) -> None:
    """Pictures must be this post's own; links must be https or a page of the site."""
    photos = photos_of(db, post.id)
    urls = {media_service.url(p.storage_key) for p in photos}
    cover = content.get("cover_photo_id")
    if cover and cover not in {str(p.id) for p in photos}:
        _refuse("The cover must be one of this post's photos")
    body = content.get("body", "")
    if "]:" in body:
        _refuse('Write links as [words](address); "]:" is not allowed')
    for picture in _PICTURE.finditer(body):
        if picture.group(1) not in urls:
            _refuse(f"Not one of this post's photos: {picture.group(1)[:200]}")
    rest = _PICTURE.sub("", body)
    if "![" in rest:
        _refuse("Add pictures with the photo's 'Insert in text' button")
    for target in _TARGET.findall(rest):
        allowed = target.startswith("https://") or _SITE_PATH.match(target)
        if not allowed or _ENTITY.search(target):
            _refuse(f"A link must start https:// or / : {target[:200]}")
    for target in _AUTOLINK.findall(rest):
        if not target.startswith("https://"):
            _refuse(f"A link must start https:// or / : {target[:200]}")


def add_photo(
    db: Session,
    user: User,
    post_id: UUID,
    content_type: str,
    data: bytes,
    alt: Optional[str],
    store: Optional[S3Store],
) -> JournalPhoto:
    post = get_locked(db, post_id, None)
    require_edit(db, user, post)
    if len(photos_of(db, post.id)) >= MAX_PHOTOS:
        raise HTTPException(
            status_code=409, detail=f"A post holds up to {MAX_PHOTOS} photos"
        )
    kind, ext = media_service.validate(content_type, data)
    if kind != "image":
        raise HTTPException(status_code=415, detail="Only JPG, PNG or WebP pictures")
    ext, data, _ = media_service.optimise_image(ext, data)
    key, storage = media_service.save_public(post.id, ext, data, store)
    try:
        photo = JournalPhoto(post_id=post.id, storage_key=key, storage=storage, alt=alt)
        db.add(photo)
        db.flush()
        audit.record(db, user.id, "journal_photos", photo.id, "create")
        db.commit()
    except Exception:
        db.rollback()
        media_service.delete(key, storage, store)  # no orphan file
        raise
    return photo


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
    check_content(db, post, post.draft)
    note(db, user, post, "create")
    db.commit()
    return post


def save(
    db: Session, user: User, post_id: UUID, data: JournalContentIn, version: int
) -> JournalPost:
    post = get_locked(db, post_id, version)
    require_edit(db, user, post)
    content = _content(data)
    check_content(db, post, content)
    post.draft = content
    post.draft_state = "editing"
    post.review_note = None
    note(db, user, post, "update")
    db.commit()
    return post


def remove(
    db: Session,
    user: User,
    post_id: UUID,
    version: int,
    store: Optional[S3Store],
) -> None:
    post = get_locked(db, post_id, version)
    require_edit(db, user, post)
    if post.published_on and not can_publish(db, user):
        raise HTTPException(
            status_code=403, detail="Only the owner can delete a published post"
        )
    note(db, user, post, "delete")
    files = [(ph.storage_key, ph.storage) for ph in photos_of(db, post.id)]
    db.delete(post)
    db.commit()
    for key, storage in files:
        media_service.delete(key, storage, store)


# --------------------------------------------------------------------------- approval
def make_slug(db: Session, title: str, post_id: UUID) -> str:
    """The post's address, from the Latin letters and digits in its title."""
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    base = "-".join(re.findall(r"[a-z0-9]+", plain.lower()))[:70].rstrip("-")
    base = base or f"post-{post_id.hex[:8]}"
    # ponytail: two posts with one title published in the same instant would hit the
    # unique column and fail once; publishing again works
    slug, n = base, 1
    while (
        slug in RESERVED_SLUGS
        or db.query(JournalPost.id).filter(JournalPost.slug == slug).first()
    ):
        n += 1
        slug = f"{base}-{n}"
    return slug


def _ready(post: JournalPost) -> dict:
    """The draft, if it is complete enough to be shown."""
    if post.draft is None:
        raise HTTPException(status_code=409, detail="There are no changes waiting")
    if not post.draft.get("summary"):
        _refuse("Add a summary first")
    return post.draft


def _decide(user: User, post: JournalPost) -> None:
    post.decided_at, post.decided_by = _now(), user.id


def submit(db: Session, user: User, post_id: UUID, version: int) -> JournalPost:
    post = get_locked(db, post_id, version)
    require_edit(db, user, post)
    _ready(post)
    post.draft_state, post.submitted_at, post.review_note = "submitted", _now(), None
    note(db, user, post, "submit")
    db.commit()
    return post


def publish(db: Session, user: User, post_id: UUID, version: int) -> JournalPost:
    """Show the draft to the public. For a manager's post this is the approval."""
    post = get_locked(db, post_id, version)
    draft = _ready(post)
    check_content(db, post, draft)
    if not post.slug:
        post.slug = make_slug(db, draft["title"], post.id)
    post.published_on = post.published_on or today_india()
    post.live, post.draft, post.draft_state, post.review_note = draft, None, None, None
    _decide(user, post)
    note(db, user, post, "publish")
    db.commit()
    return post


def send_back(
    db: Session, user: User, post_id: UUID, version: int, reason: str
) -> JournalPost:
    post = get_locked(db, post_id, version)
    if post.draft_state != "submitted":
        raise HTTPException(
            status_code=409, detail="This post was not sent for approval"
        )
    post.draft_state, post.review_note = "returned", reason
    _decide(user, post)
    note(db, user, post, "return")
    db.commit()
    return post


def unpublish(db: Session, user: User, post_id: UUID, version: int) -> JournalPost:
    """Take a post off the website. Its address and first date are kept."""
    post = get_locked(db, post_id, version)
    if post.live is None:
        raise HTTPException(status_code=409, detail="This post is not on the website")
    if post.draft is None:
        post.draft, post.draft_state = post.live, "editing"
    post.live = None
    note(db, user, post, "unpublish")
    db.commit()
    return post


# --------------------------------------------------------------------------- public
def _cards(db: Session, posts: List[JournalPost]) -> List[PublicJournalCard]:
    wanted = [p.live["cover_photo_id"] for p in posts if p.live.get("cover_photo_id")]
    covers = {
        str(ph.id): ph
        for ph in db.query(JournalPhoto).filter(JournalPhoto.id.in_(wanted))
    }
    out = []
    for p in posts:
        cover = covers.get(p.live.get("cover_photo_id"))
        out.append(
            PublicJournalCard(
                slug=p.slug,
                title=p.live["title"],
                summary=p.live["summary"],
                date=p.published_on,
                tags=p.live["tags"],
                cover_url=media_service.url(cover.storage_key) if cover else None,
                cover_alt=cover.alt if cover else None,
                minutes=max(1, round(len(p.live["body"].split()) / 200)),
            )
        )
    return out


def _live(db: Session):
    return db.query(JournalPost).filter(JournalPost.live.isnot(None))


def public_list(db: Session, limit: int, offset: int) -> List[PublicJournalCard]:
    posts = (
        _live(db)
        .order_by(JournalPost.published_on.desc(), JournalPost.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return _cards(db, posts)


def public_post(db: Session, slug: str) -> PublicJournalPost:
    post = _live(db).filter(JournalPost.slug == slug).first()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return PublicJournalPost(
        **_cards(db, [post])[0].model_dump(), body=post.live["body"]
    )
