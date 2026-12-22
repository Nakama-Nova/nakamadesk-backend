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
    CustomizerIn,
    CustomizerOut,
    CustomPageItem,
    CustomPagesIn,
    FormFieldItem,
    FormFieldsIn,
    PluginsSettings,
    PreviewLink,
    PromoItem,
    PromosIn,
    RibbonIn,
    RibbonRow,
    SiteTextIn,
    SiteTextRow,
    StatsOut,
)
from app.services import (
    media_service,
    site_builder,
    site_customizer,
    site_service,
    site_texts,
)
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


@router.get("/customizer", response_model=CustomizerOut)
def get_customizer(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """Theme preset, footer widget toggles, and homepage section order."""
    return site_customizer.get_staff(db)


@router.put("/customizer", response_model=CustomizerOut)
def put_customizer(
    body: CustomizerIn,
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    """Save (and optionally publish) theme preset, widget toggles, and homepage section order."""
    return site_customizer.save(
        db,
        body.theme.model_dump(),
        [s.model_dump() for s in body.sections],
        current_user.id,
        publish_now=body.publish_now,
    )


@router.get("/pages", response_model=List[CustomPageItem])
def get_pages(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    return site_builder.list_pages(db)


@router.put("/pages", response_model=List[CustomPageItem])
def put_pages(
    body: CustomPagesIn,
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    return site_builder.save_pages(
        db, [p.model_dump() for p in body.pages], current_user.id
    )


@router.get("/promos", response_model=List[PromoItem])
def get_promos(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    return site_builder.list_promos(db)


@router.put("/promos", response_model=List[PromoItem])
def put_promos(
    body: PromosIn,
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    return site_builder.save_promos(
        db, [p.model_dump() for p in body.promos], current_user.id
    )


@router.get("/form-fields", response_model=List[FormFieldItem])
def get_form_fields(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    return site_builder.list_form_fields(db)


@router.put("/form-fields", response_model=List[FormFieldItem])
def put_form_fields(
    body: FormFieldsIn,
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    return site_builder.save_form_fields(
        db, [f.model_dump() for f in body.fields], current_user.id
    )


@router.get("/plugins", response_model=PluginsSettings)
def get_plugins(
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    return site_builder.get_plugins(db, public=False)


@router.put("/plugins", response_model=PluginsSettings)
def put_plugins(
    body: PluginsSettings,
    current_user: User = Depends(require("site:content:manage")),
    db: Session = Depends(get_db),
):
    return site_builder.save_plugins(db, body.model_dump(), current_user.id)
