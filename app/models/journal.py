"""The website's Journal: posts written by the owner and managers, and their photos."""

import uuid

from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.base import Base
from app.models.site_content import _now


def _id():
    return Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def _user():
    return Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class JournalPost(Base):
    """
    One post. `live` is what the public sees (null until first published); `draft` is the
    pending version (null when there are no changes). Both hold
    {title, summary, body, tags, cover_photo_id}. `version` rises with every change.
    """

    __tablename__ = "journal_posts"

    id = _id()
    slug = Column(String(80), nullable=True, unique=True)  # fixed at first publish
    live = Column(JSONB(none_as_null=True), nullable=True)
    draft = Column(JSONB(none_as_null=True), nullable=True)
    draft_state = Column(String(10), nullable=True)  # editing, submitted, returned
    review_note = Column(String(500), nullable=True)
    author_id = _user()
    version = Column(Integer, nullable=False, default=1, server_default=text("1"))
    published_on = Column(Date, nullable=True)  # first publish, the day in India
    submitted_at = Column(DateTime, nullable=True)
    decided_at = Column(DateTime, nullable=True)
    decided_by = _user()
    created_at = Column(DateTime, nullable=False, default=_now)
    updated_at = Column(DateTime, nullable=False, default=_now, onupdate=_now)


class JournalPhoto(Base):
    __tablename__ = "journal_photos"

    id = _id()
    post_id = Column(
        UUID(as_uuid=True),
        ForeignKey("journal_posts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    storage_key = Column(String(300), nullable=False)
    storage = Column(String(10), nullable=False)  # as media_service.save_public says
    alt = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=_now)
