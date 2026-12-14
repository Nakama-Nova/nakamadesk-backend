"""
Staff side of the website's own content: the announcement in the top bar and the ribbons
(new, bestseller...) on product photos. OWNER and MANAGER only.

`/site/admin` is a small page for editing both in a browser: it asks for the staff login,
keeps the session in the page only (nothing is stored), and talks to the routes below.
"""

from pathlib import Path
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.db.deps import get_db, get_uow
from app.iam.service import require
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.site import (
    AnnouncementIn,
    AnnouncementOut,
    BannerIn,
    BannerOut,
    PreviewLink,
    RibbonIn,
    RibbonRow,
    SiteTextIn,
    SiteTextRow,
    StatsOut,
)
from app.services import media_service, site_service, site_texts
from app.services.object_store import S3Store, get_store_or_none

router = APIRouter(prefix="/site", tags=["Website content"])

PAGE = Path(__file__).resolve().parent.parent / "static" / "site" / "admin.html"
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    # img-src: the logo and the preview of the banner's picture, a /media/ path on this server
    "Content-Security-Policy": (
        "default-src 'none'; img-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}


@router.get("/admin", include_in_schema=False)
def admin_page():
    """The page for editing the announcement and ribbons (it logs in with the staff login)."""
    return FileResponse(PAGE, media_type="text/html", headers=PAGE_HEADERS)


@router.get("/announcement", response_model=Optional[AnnouncementOut])
def get_announcement(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """The saved announcement (even when it is switched off or not showing now), or null."""
    return site_service.staff_announcement(db)


@router.put("/announcement", response_model=AnnouncementOut)
def put_announcement(
    body: AnnouncementIn,
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """Save the announcement. Switch it off with enabled=false; it also ends by itself after ends_on."""
    return site_service.save_announcement(db, body, current_user.id)


@router.get("/ribbons", response_model=List[RibbonRow])
def get_ribbons(
    current_user: User = Depends(require("site:content:manage")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Every published product with its ribbon (if any)."""
    return site_service.list_ribbon_rows(uow)


@router.put("/ribbons/{item_id}", response_model=RibbonRow)
def put_ribbon(
    item_id: UUID,
    body: RibbonIn,
    current_user: User = Depends(require("site:content:manage")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Set a product's ribbon (new, bestseller, few_left, offer), or null to remove it."""
    return site_service.set_ribbon(uow, item_id, body.ribbon)


@router.get("/banner", response_model=Optional[BannerOut])
def get_banner(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """The saved home-page banner (even when switched off or not showing now), or null."""
    return site_service.staff_banner(db)


@router.put("/banner", response_model=BannerOut)
def put_banner(
    body: BannerIn,
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """
    Save the banner. For a video, paste its YouTube link or Instagram reel link in `media_link`:
    only the video's id is kept. A picture is added with POST /site/banner/image after saving.
    """
    return site_service.save_banner(db, body, current_user.id)


@router.post("/banner/image", response_model=BannerOut)
async def post_banner_image(
    file: UploadFile = File(...),
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """Upload the banner's picture (JPG, PNG or WebP, 8 MB max). It is shrunk to web size."""
    data = await file.read(media_service.max_read_size())
    return site_service.save_banner_image(
        db, file.content_type or "", data, store, current_user.id
    )


@router.get("/texts", response_model=List[SiteTextRow])
def get_texts(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """The words on the website that can be changed, with what is saved for each."""
    return site_texts.rows(db)


@router.put("/texts/{key}", response_model=List[SiteTextRow])
def put_text(
    key: str,
    body: SiteTextIn,
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """
    Keep a change to one text as a draft (null or nothing: back to the original words).
    The website does not change until the drafts are published.
    """
    return site_texts.save(db, key, body.value, current_user.id)


@router.post("/texts/{key}/picture", response_model=List[SiteTextRow])
async def post_text_picture(
    key: str,
    file: UploadFile = File(...),
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """A new photo for one place on the website (JPG, PNG or WebP, 8 MB max). Saved as a draft."""
    data = await file.read(media_service.max_read_size())
    return site_texts.save_picture(
        db, key, file.content_type or "", data, store, current_user.id
    )


@router.post("/texts/publish", response_model=List[SiteTextRow])
def publish_texts(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """Put every draft on the website."""
    return site_texts.publish(db, current_user.id)


@router.post("/texts/discard", response_model=List[SiteTextRow])
def discard_texts(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """Throw every draft away."""
    return site_texts.discard(db)


@router.post("/texts/preview-link", response_model=PreviewLink)
def text_preview_link(
    current_user: User = Depends(require("site:content:manage")),
):
    """A link that shows the website with the drafts in place, for one hour."""
    return {"url": site_texts.preview_link(current_user.id)}


@router.get("/stats", response_model=StatsOut)
def get_stats(
    days: int = Query(30, ge=1, le=365),
    current_user: User = Depends(require("site:stats:read")),
    db: Session = Depends(get_db),
):
    """Visitor numbers for the last `days` days: views, most viewed pages, actions, a line per day."""
    return site_service.stats(db, days)
