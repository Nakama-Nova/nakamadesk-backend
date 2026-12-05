"""Journal posts, as staff and the public see them."""

import datetime as dt
from datetime import date, datetime
from typing import List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing_extensions import Annotated

Tag = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)
]


class JournalContentIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=20000)
    tags: List[Tag] = Field(default_factory=list, max_length=5)
    cover_photo_id: Optional[UUID] = None


class VersionIn(BaseModel):
    version: int


class JournalSaveIn(JournalContentIn):
    version: int


class ReturnIn(VersionIn):
    model_config = ConfigDict(str_strip_whitespace=True)

    note: str = Field(min_length=1, max_length=500)


class JournalPhotoOut(BaseModel):
    id: UUID
    url: str
    alt: Optional[str]


class JournalPostOut(BaseModel):
    id: UUID
    slug: Optional[str]
    live: Optional[dict]
    draft: Optional[dict]
    draft_state: Optional[str]
    review_note: Optional[str]
    version: int
    published_on: Optional[date]
    mine: bool
    can_edit: bool
    can_publish: bool
    photos: List[JournalPhotoOut]


class JournalRow(BaseModel):
    id: UUID
    title: str
    status: str  # live, live_with_changes, editing, submitted, returned
    version: int
    mine: bool
    updated_at: datetime


class PublicJournalCard(BaseModel):
    slug: str
    title: str
    summary: str
    date: dt.date
    tags: List[str]
    cover_url: Optional[str]
    cover_alt: Optional[str]
    minutes: int


class PublicJournalPost(PublicJournalCard):
    body: str
