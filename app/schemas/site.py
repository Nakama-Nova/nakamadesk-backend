"""Schemas for staff editing of the website's announcement bar and product ribbons."""

import re
from datetime import date, datetime
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

Ribbon = Literal["new", "bestseller", "few_left", "offer"]


class AnnouncementIn(BaseModel):
    message: str = Field(min_length=3, max_length=160)
    link_url: Optional[str] = Field(default=None, max_length=300)
    link_label: Optional[str] = Field(default=None, max_length=30)
    starts_on: Optional[date] = None
    ends_on: Optional[date] = None
    enabled: bool = True

    @field_validator("message", "link_label")
    @classmethod
    def _tidy(cls, v):
        if v is None:
            return v
        v = " ".join(v.split())
        return v or None

    @field_validator("link_url")
    @classmethod
    def _safe_link(cls, v):
        """Only a page on this site (/shop) or an https address: never javascript: and the like."""
        if v is None or not v.strip():
            return None
        v = v.strip()
        if re.fullmatch(r"/[A-Za-z0-9\-._~/?#=&%]*", v) and not v.startswith("//"):
            return v
        if re.fullmatch(r"https://[^\s<>\"']+", v):
            return v
        raise ValueError(
            "The link must be a page on this site (like /shop) or start with https://"
        )

    @model_validator(mode="after")
    def _dates(self):
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValueError("The end date must not be before the start date")
        return self


class AnnouncementOut(BaseModel):
    message: str
    link_url: Optional[str] = None
    link_label: Optional[str] = None
    starts_on: Optional[date] = None
    ends_on: Optional[date] = None
    enabled: bool
    showing_now: bool
    updated_at: datetime


class RibbonIn(BaseModel):
    ribbon: Optional[Ribbon] = None  # null removes the ribbon


class RibbonRow(BaseModel):
    item_id: UUID
    name: str
    slug: Optional[str] = None
    ribbon: Optional[str] = None


# ---- the home-page banner
YOUTUBE = re.compile(
    r"^https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|embed/|live/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})(?:[?&#/].*)?$"
)
INSTAGRAM = re.compile(
    r"^https?://(?:www\.)?instagram\.com/(?:[A-Za-z0-9_.]+/)?(reels?|p|tv)/([A-Za-z0-9_-]{5,30})(?:[/?#].*)?$"
)


def read_video_link(kind: str, link: str):
    """(video id, variant) from a pasted YouTube or Instagram link, or None if it is not one."""
    link = (link or "").strip()
    if kind == "youtube":
        m = YOUTUBE.match(link)
        return (m.group(1), None) if m else None
    if kind == "instagram":
        m = INSTAGRAM.match(link)
        if not m:
            return None
        return (m.group(2), "reel" if m.group(1) in ("reel", "reels", "tv") else "p")
    return None


class BannerIn(BaseModel):
    headline: str = Field(min_length=3, max_length=80)
    body: Optional[str] = Field(default=None, max_length=240)
    media_kind: Literal["none", "image", "youtube", "instagram"] = "none"
    media_link: Optional[str] = Field(
        default=None, max_length=300
    )  # the YouTube / Instagram link
    button_url: Optional[str] = Field(default=None, max_length=300)
    button_label: Optional[str] = Field(default=None, max_length=30)
    starts_on: Optional[date] = None
    ends_on: Optional[date] = None
    enabled: bool = True

    @field_validator("headline", "body", "button_label")
    @classmethod
    def _tidy(cls, v):
        if v is None:
            return v
        return " ".join(v.split()) or None

    @field_validator("button_url")
    @classmethod
    def _safe_link(cls, v):
        return AnnouncementIn._safe_link.__func__(
            cls, v
        )  # the same rule as the announcement

    @model_validator(mode="after")
    def _check(self):
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValueError("The end date must not be before the start date")
        if self.media_kind in ("youtube", "instagram"):
            if not read_video_link(self.media_kind, self.media_link or ""):
                what = (
                    "YouTube"
                    if self.media_kind == "youtube"
                    else "Instagram reel or post"
                )
                raise ValueError(f"That does not look like a {what} link")
        return self


class BannerOut(BaseModel):
    headline: str
    body: Optional[str] = None
    media_kind: str
    media_link: Optional[str] = (
        None  # a link that opens the video, to show staff what is saved
    )
    image_url: Optional[str] = None
    button_url: Optional[str] = None
    button_label: Optional[str] = None
    starts_on: Optional[date] = None
    ends_on: Optional[date] = None
    enabled: bool
    showing_now: bool
    updated_at: datetime


# ---- words on the pages
class SiteTextIn(BaseModel):
    value: Optional[str] = Field(default=None, max_length=20000)  # null: the original


class SiteTextRow(BaseModel):
    key: str
    group: str
    label: str
    max_length: int
    lines: int
    original: str
    value: Optional[str] = None  # what visitors see (null: the original)
    draft: Optional[str] = None  # not published yet (empty: back to the original)


class PreviewLink(BaseModel):
    url: str


# ---- visitor numbers
class StatDay(BaseModel):
    day: date
    views: int
    events: int


class StatRow(BaseModel):
    key: str
    count: int


class StatsOut(BaseModel):
    days: int
    views: int
    pages: List[StatRow]  # most viewed first
    events: List[StatRow]  # action name and how many times
    per_day: List[StatDay]


# ---- WordPress-style theme & homepage section builder
class ThemeSettings(BaseModel):
    preset: Literal["heritage", "festive", "modern", "monochrome"] = "heritage"
    accent_color: str = Field(default="", max_length=7)
    show_visitor_counter: bool = True
    show_live_clock: bool = True
    show_locations_map: bool = True

    @field_validator("accent_color")
    @classmethod
    def _hex(cls, v):
        v = (v or "").strip()
        if not v:
            return ""
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", v):
            raise ValueError("Accent colour must be a 6-digit hex code like #BF830B")
        return v.upper()


class SectionItem(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    label: str = Field(default="", max_length=80)
    enabled: bool = True


class ThemePreset(BaseModel):
    id: str
    name: str
    description: str


class CustomizerIn(BaseModel):
    theme: ThemeSettings
    sections: List[SectionItem]
    publish_now: bool = True


class PublicCustomizerOut(BaseModel):
    theme: ThemeSettings
    sections: List[SectionItem]


class CustomizerOut(PublicCustomizerOut):
    has_draft: bool = False
    presets: List[ThemePreset]


# ---- WordPress-style pages, promos, form fields, and plugins
class CustomPageItem(BaseModel):
    slug: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=120)
    subtitle: str = Field(default="", max_length=240)
    body: str = Field(default="", max_length=20000)
    published: bool = True
    show_in_nav: bool = False


class CustomPagesIn(BaseModel):
    pages: List[CustomPageItem]


class PromoItem(BaseModel):
    code: str = Field(min_length=1, max_length=24)
    discount_type: Literal["percent", "flat"] = "percent"
    value: float = Field(gt=0)
    min_order: float = Field(default=0, ge=0)
    expires_on: Optional[date] = None
    enabled: bool = True
    description: str = Field(default="", max_length=160)


class PromosIn(BaseModel):
    promos: List[PromoItem]


class PromoValidateIn(BaseModel):
    code: str = Field(min_length=1, max_length=24)
    order_total: float = Field(default=0, ge=0)


class FormFieldItem(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=80)
    field_type: Literal["text", "textarea", "select"] = "text"
    required: bool = False
    options: List[str] = Field(default_factory=list)
    enabled: bool = True


class FormFieldsIn(BaseModel):
    fields: List[FormFieldItem]


class PublicPluginsOut(BaseModel):
    enable_custom_orders: bool = True
    enable_reviews: bool = True
    enable_whatsapp_button: bool = True
    enable_promo_codes: bool = True


class PluginsSettings(PublicPluginsOut):
    webhook_url: str = Field(default="", max_length=300)
    notify_on_enquiry: bool = True
    notify_on_order: bool = True

