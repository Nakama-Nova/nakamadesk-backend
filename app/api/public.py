"""
Public website API: no login, read-mostly, rate limited.

Staff never call these; the storefront does. Costs, stock counts and other
customers' data are never returned.
"""

from typing import Dict, List, Optional
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.ratelimit import public_rate_limit
from app.db.deps import get_db, get_uow
from app.repositories.base import AbstractUnitOfWork
from app.schemas.journal import PublicJournalCard, PublicJournalPost
from app.schemas.public import (
    BrevoWebhookEvent,
    CheckoutRequest,
    CommentReceived,
    CommentSubmit,
    DeliveryCheck,
    EnquiryRequest,
    HitIn,
    HitOut,
    NewsletterStatus,
    NewsletterSubscribe,
    NewsletterToken,
    PayConfirm,
    PaymentInfo,
    PayStart,
    PayStarted,
    PublicAnnouncement,
    PublicBanner,
    PublicComment,
    PublicLocation,
    PublicOrder,
    PublicProduct,
    PublicSettings,
    PublicVisitors,
)
from app.services import (
    brand,
    comment_service,
    enquiry_photo_service,
    journal_service,
    newsletter_service,
    order_progress_service,
    public_service,
    razorpay_service,
    recommendation_service,
    site_service,
    site_texts,
    webhook_service,
)
from app.services.object_store import get_store_or_none

router = APIRouter(prefix="/public", tags=["Public website"])


@router.get("/logo.jpg", response_class=FileResponse)
def logo():
    """The shop's logo, for emails and the server's own pages."""
    return FileResponse(
        brand.LOGO_PATH,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/catalog", response_model=List[PublicProduct])
def catalog(
    q: Optional[str] = Query(
        None, max_length=100, description="Search name/description"
    ),
    category: Optional[str] = Query(None, max_length=100),
    limit: int = Query(24, ge=1, le=50),
    offset: int = Query(0, ge=0),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Published products, A to Z."""
    return public_service.list_catalog(uow, q, category, limit, offset)


@router.get("/catalog/{slug}", response_model=PublicProduct)
def product(slug: str, uow: AbstractUnitOfWork = Depends(get_uow)):
    """One published product with its photos and (if any) 3D model."""
    return public_service.get_product(uow, slug)


@router.get("/recommendations", response_model=List[PublicProduct])
def recommendations(
    seen: str = Query("", max_length=1000, description="Slugs looked at, by comma"),
    limit: int = Query(4, ge=1, le=12),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Pieces to show next to the ones in `seen`; best sellers when it is empty. Nothing
    about the visitor is kept.
    """
    slugs = [s for s in seen.split(",") if s][:10]
    return recommendation_service.recommend(uow, seed_slugs=slugs, limit=limit)


@router.get("/settings", response_model=PublicSettings)
def public_settings(db: Session = Depends(get_db)):
    """The shop's details and promises as the owner last saved them."""
    return public_service.public_settings(db)


@router.get("/payment-info", response_model=PaymentInfo)
def payment_info(db: Session = Depends(get_db)):
    """How to pay: confirm with staff by phone, then cash or UPI."""
    return public_service.payment_info(db)


@router.get("/delivery-check", response_model=DeliveryCheck)
def delivery_check(
    pincode: str = Query(..., pattern=r"^\d{6}$"), db: Session = Depends(get_db)
):
    """Do we deliver to this pincode?"""
    return DeliveryCheck(
        pincode=pincode, serviceable=public_service.is_serviceable(db, pincode)
    )


@router.post(
    "/checkout",
    response_model=PublicOrder,
    status_code=201,
    dependencies=[Depends(public_rate_limit("checkout"))],
)
def checkout(
    req: CheckoutRequest,
    background: BackgroundTasks,
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Guest checkout. Creates a draft order; nothing is charged. Staff confirm by
    phone, then the customer pays an advance by UPI. Prices come from the server.
    """
    order = public_service.checkout(uow, req, background=background)
    webhook_service.notify_public_event(
        uow.session,
        "order.created",
        {
            "order_number": order.order_number,
            "total": str(order.total),
            "status": order.status,
        },
        background=background,
    )
    return order


@router.post(
    "/enquiry",
    response_model=PublicOrder,
    status_code=201,
    dependencies=[Depends(public_rate_limit("enquiry"))],
)
def enquiry(
    req: EnquiryRequest,
    background: BackgroundTasks,
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Custom piece request. Creates a draft custom order for staff to quote."""
    order = public_service.enquiry(uow, req)
    webhook_service.notify_public_event(
        uow.session,
        "enquiry.created",
        {
            "order_number": order.order_number,
            "status": order.status,
        },
        background=background,
    )
    return order


@router.post(
    "/orders/{order_number}/photos",
    status_code=201,
    dependencies=[Depends(public_rate_limit("enquiry-photo"))],
)
def add_enquiry_photo(
    order_number: str,
    phone: str = Form(..., max_length=20),
    file: UploadFile = File(...),
    store=Depends(get_store_or_none),
    db: Session = Depends(get_db),
):
    """Attach a picture (up to 3) to a custom-order request. Only staff can see it."""
    data = file.file.read(enquiry_photo_service.MAX_BYTES + 1)
    count = enquiry_photo_service.add(
        db, order_number, phone, file.content_type or "", data, store
    )
    return {"photos": count}


@router.get(
    "/orders/{order_number}",
    response_model=PublicOrder,
    dependencies=[Depends(public_rate_limit("track"))],
)
def track_order(
    order_number: str,
    phone: str = Query(..., max_length=20),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Order status. Needs the order number AND the phone it was placed with."""
    order = public_service.order_for_phone(uow, order_number, phone)
    return razorpay_service.show(uow.session, order)


@router.get(
    "/orders/{order_number}/progress-photos/{photo_id}",
    response_class=Response,
    dependencies=[Depends(public_rate_limit("track"))],
)
def public_progress_photo(
    order_number: str,
    photo_id: UUID,
    phone: str = Query(..., max_length=20),
    store=Depends(get_store_or_none),
    db: Session = Depends(get_db),
):
    """Serve a workshop progress photo when order_number and phone match."""
    return Response(
        order_progress_service.read_image_for_customer(
            db, order_number, phone, photo_id, store
        ),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.post(
    "/orders/{order_number}/pay",
    response_model=PayStarted,
    dependencies=[Depends(public_rate_limit("pay"))],
)
def start_payment(order_number: str, body: PayStart, db: Session = Depends(get_db)):
    """Open a Razorpay payment for a confirmed order: part of it or all that is due."""
    return razorpay_service.start(db, order_number, body.phone, body.amount)


@router.post(
    "/orders/{order_number}/pay/confirm",
    response_model=PublicOrder,
    dependencies=[Depends(public_rate_limit("pay"))],
)
def confirm_payment(
    order_number: str,
    body: PayConfirm,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Check the payment with Razorpay and put it on the order."""
    return razorpay_service.confirm(
        db,
        order_number,
        body.phone,
        body.gateway_order_id,
        body.payment_id,
        body.signature,
        background,
    )


async def _raw_body(request: Request) -> bytes:
    return await request.body()


@router.post(
    "/razorpay/webhook",
    dependencies=[Depends(public_rate_limit("razorpay", per_minute=120))],
)
def razorpay_webhook(
    request: Request,
    background: BackgroundTasks,
    raw: bytes = Depends(_raw_body),
    db: Session = Depends(get_db),
):
    """Called by Razorpay. Signed with the webhook secret; anything else is refused."""
    razorpay_service.webhook(
        db, raw, request.headers.get("x-razorpay-signature", ""), background
    )
    return {"ok": True}


@router.get("/announcement", response_model=Optional[PublicAnnouncement])
def announcement(db: Session = Depends(get_db)):
    """The line for the top bar of the website, or null when there is none right now."""
    return site_service.public_announcement(db)


@router.get("/banner", response_model=Optional[PublicBanner])
def banner(db: Session = Depends(get_db)):
    """The feature banner for the home page, or null when there is none right now."""
    return site_service.public_banner(db)


@router.get("/texts", response_model=Dict[str, str])
def texts(
    preview: Optional[str] = Query(None, max_length=1000),
    db: Session = Depends(get_db),
):
    """
    Words the shop has changed on the website, by name. With the `preview` key from
    the staff app, unpublished drafts are included.
    """
    if preview:
        site_texts.check_preview(preview)
    return site_texts.public(db, preview=bool(preview))


@router.get("/customizer")
def public_customizer(
    preview: Optional[str] = Query(None, max_length=1000),
    db: Session = Depends(get_db),
):
    """Active theme preset, widget toggles, and homepage section order."""
    from app.services import site_customizer

    if preview:
        site_texts.check_preview(preview)
    return site_customizer.get_public(db, preview=bool(preview))


@router.get("/pages")
def public_pages(db: Session = Depends(get_db)):
    """Published custom CMS pages."""
    from app.services import site_builder

    return site_builder.list_pages(db, public_only=True)


@router.get("/pages/{slug}")
def public_page(slug: str, db: Session = Depends(get_db)):
    """Single published custom CMS page by slug."""
    from app.services import site_builder

    return site_builder.get_public_page(db, slug)


@router.post(
    "/promos/validate",
    dependencies=[Depends(public_rate_limit("promo", per_minute=30))],
)
def validate_promo(body: dict, db: Session = Depends(get_db)):
    """Validate a promo code against an order total."""
    from pydantic import ValidationError

    from app.schemas.site import PromoValidateIn
    from app.services import site_builder

    try:
        parsed = PromoValidateIn(**body)
    except ValidationError as exc:
        raise HTTPException(422, detail=exc.errors()) from exc
    return site_builder.validate_promo(db, parsed.code, parsed.order_total)


@router.get("/form-fields")
def public_form_fields(db: Session = Depends(get_db)):
    """Enabled custom fields for the storefront enquiry form."""
    from app.services import site_builder

    return site_builder.list_form_fields(db, public_only=True)


@router.get("/plugins")
def public_plugins(db: Session = Depends(get_db)):
    """Enabled storefront feature modules."""
    from app.services import site_builder

    return site_builder.get_plugins(db, public=True)


@router.get("/journal", response_model=List[PublicJournalCard])
def journal_list(
    limit: int = Query(50, ge=1, le=50),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """Published Journal posts, newest first."""
    return journal_service.public_list(db, limit, offset)


@router.get("/journal/{slug}", response_model=PublicJournalPost)
def journal_post(slug: str, db: Session = Depends(get_db)):
    return journal_service.public_post(db, slug)


@router.post(
    "/hit",
    response_model=HitOut,
    status_code=202,
    dependencies=[Depends(public_rate_limit("hit", per_minute=120))],
)
def hit(body: HitIn, request: Request, db: Session = Depends(get_db)):
    """
    Count one page view or action for the website's own visitor numbers. Stores only a daily
    count per page or action: no address, cookie or other identifier. Always answers the same.
    """
    site_service.record_hit(
        db, body.kind, body.key, request.headers.get("user-agent", "")
    )
    return HitOut()


@router.get("/visitors", response_model=PublicVisitors)
def visitors(db: Session = Depends(get_db)):
    """Total and today's visitor counts for the website footer."""
    return site_service.public_visitors(db)


@router.get("/locations", response_model=List[PublicLocation])
def locations(db: Session = Depends(get_db)):
    """Active store and workshop locations for the website map preview."""
    return public_service.public_locations(db)


@router.get("/comments", response_model=List[PublicComment])
def comments(
    limit: int = Query(
        comment_service.PUBLIC_LIMIT, ge=1, le=comment_service.PUBLIC_LIMIT
    ),
    offset: int = Query(0, ge=0),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """What customers said, only the ones staff approved."""
    return comment_service.list_public(uow, limit, offset)


@router.post(
    "/comments",
    response_model=CommentReceived,
    status_code=201,
    dependencies=[Depends(public_rate_limit("comments"))],
)
def send_comment(body: CommentSubmit, uow: AbstractUnitOfWork = Depends(get_uow)):
    """
    A customer's comment about their order. Needs the order number AND the phone it was
    placed with, and the order must be confirmed. It is held until staff approve it.
    """
    comment_service.submit(uow, body)
    return CommentReceived(status="received")


@router.post(
    "/newsletter/subscribe",
    response_model=NewsletterStatus,
    status_code=202,
    dependencies=[Depends(public_rate_limit("newsletter"))],
)
def newsletter_subscribe(body: NewsletterSubscribe, db: Session = Depends(get_db)):
    """Ask for the newsletter: emails a confirmation link. Same reply for every address."""
    newsletter_service.subscribe(db, body.email, body.source, body.website)
    return NewsletterStatus(status="check_your_email")


@router.post(
    "/newsletter/confirm",
    response_model=NewsletterStatus,
    dependencies=[Depends(public_rate_limit("newsletter"))],
)
def newsletter_confirm(body: NewsletterToken, db: Session = Depends(get_db)):
    """The link in the confirmation email: adds the address to the mailing list."""
    newsletter_service.confirm(db, body.token)
    return NewsletterStatus(status="confirmed")


@router.post(
    "/newsletter/unsubscribe",
    response_model=NewsletterStatus,
    dependencies=[Depends(public_rate_limit("newsletter"))],
)
def newsletter_unsubscribe(body: NewsletterToken, db: Session = Depends(get_db)):
    """The link in every email: takes the address off the mailing list."""
    newsletter_service.unsubscribe(db, body.token)
    return NewsletterStatus(status="unsubscribed")


def _brevo_webhook_auth(
    secret: Optional[str] = Query(None, max_length=200),
    x_webhook_secret: Optional[str] = Header(None, max_length=200),
) -> None:
    """The shared secret, in the `X-Webhook-Secret` header or the `?secret=` of the URL."""
    newsletter_service.check_webhook_secret(x_webhook_secret, secret)


# Called by Brevo's servers, not a browser: no CORS. Deliberately NOT behind
# public_rate_limit: that limiter is per IP and Brevo sends bursts from a handful of IPs
# (and retries), so it would answer 429 to real events. The secret is the gate instead.
@router.post(
    "/newsletter/brevo-webhook",
    dependencies=[Depends(_brevo_webhook_auth)],
)
def newsletter_brevo_webhook(body: BrevoWebhookEvent, db: Session = Depends(get_db)):
    """Brevo tells us someone unsubscribed, hard-bounced or marked a campaign as spam."""
    newsletter_service.apply_brevo_event(db, body.event, body.email, body.list_id)
    return {"status": "ok"}


@router.get("/downloads", dependencies=[Depends(public_rate_limit("downloads"))])
def public_downloads():
    """Latest Windows (.exe) and Android (.apk) releases for the public downloads page."""
    from app.core.config import settings
    from app.services import release_service

    def _shape(rel: Optional[dict], target: str) -> Optional[dict]:
        if not rel:
            return None
        return {
            "version": rel["version"],
            "notes": rel.get("notes") or "",
            "file_name": rel["installer_name"],
            "size": rel["size"],
            "sha256": rel["sha256"],
            "download_url": f"/public/downloads/{target}/{rel['version']}",
        }

    desktop = release_service.latest() if settings.GITHUB_RELEASES_REPO else None
    desktop_linux_deb = (
        release_service.latest_linux_deb() if settings.GITHUB_RELEASES_REPO else None
    )
    desktop_linux_tar = (
        release_service.latest_linux_tar() if settings.GITHUB_RELEASES_REPO else None
    )
    desktop_macos = (
        release_service.latest_macos() if settings.GITHUB_RELEASES_REPO else None
    )
    mobile = (
        release_service.latest_mobile()
        if settings.GITHUB_MOBILE_RELEASES_REPO
        else None
    )
    return {
        "desktop": _shape(desktop, "desktop"),
        "desktop_linux_deb": _shape(desktop_linux_deb, "desktop_linux_deb"),
        "desktop_linux_tar": _shape(desktop_linux_tar, "desktop_linux_tar"),
        "desktop_macos": _shape(desktop_macos, "desktop_macos"),
        "mobile": _shape(mobile, "mobile"),
    }


def _is_semver(version: str) -> bool:
    parts = version.split(".")
    return (
        len(version) <= 32
        and len(parts) == 3
        and all(p.isascii() and p.isdigit() for p in parts)
    )


@router.get(
    "/downloads/{target}/{version}",
    dependencies=[Depends(public_rate_limit("downloads"))],
)
def public_download_file(target: str, version: str):
    """Redirect to a short-lived signed download URL for the newest desktop or mobile package."""
    from app.core.config import settings
    from app.services import release_service

    target_map = {
        "desktop": (release_service.latest, settings.GITHUB_RELEASES_REPO),
        "desktop_linux_deb": (
            release_service.latest_linux_deb,
            settings.GITHUB_RELEASES_REPO,
        ),
        "desktop_linux_tar": (
            release_service.latest_linux_tar,
            settings.GITHUB_RELEASES_REPO,
        ),
        "desktop_macos": (
            release_service.latest_macos,
            settings.GITHUB_RELEASES_REPO,
        ),
        "mobile": (
            release_service.latest_mobile,
            settings.GITHUB_MOBILE_RELEASES_REPO,
        ),
    }
    if target not in target_map or not _is_semver(version):
        raise HTTPException(status_code=404, detail="Download not found")
    getter, repo = target_map[target]
    rel = getter()
    if not rel or rel["version"] != version:
        raise HTTPException(status_code=404, detail="That version is not available")
    return RedirectResponse(
        release_service.mirror_to_s3_or_github(rel, repo),
        status_code=302,
        headers={"Cache-Control": "no-store"},
    )


@router.get("/whatsapp/webhook")
def whatsapp_webhook_verify(
    hub_mode: Optional[str] = Query(None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(None, alias="hub.challenge"),
    db: Session = Depends(get_db),
):
    """Meta WhatsApp Cloud API webhook verification challenge."""
    from fastapi.responses import PlainTextResponse

    from app.services import whatsapp_bot_service

    challenge = whatsapp_bot_service.verify_webhook(
        db, hub_mode, hub_verify_token, hub_challenge
    )
    return PlainTextResponse(challenge)


@router.post("/whatsapp/webhook")
async def whatsapp_webhook_receive(
    request: Request,
    x_hub_signature_256: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """Incoming WhatsApp messages & interactive replies from Meta Cloud API."""
    from app.services import whatsapp_bot_service

    raw = await request.body()
    whatsapp_bot_service.verify_signature(db, raw, x_hub_signature_256)
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "Invalid JSON payload") from None
    return whatsapp_bot_service.handle_webhook(db, payload)
