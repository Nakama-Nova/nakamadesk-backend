"""
Owner-configurable Meta WhatsApp Cloud API settings and HP Gas-style
2-way interactive booking & tracking bot.
"""

import base64
import hashlib
import hmac
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import desc, text
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import settings
from app.models.customer import Customer
from app.models.item import Item
from app.models.order import Order
from app.models.order_progress_photo import OrderProgressPhoto
from app.models.whatsapp_bot import WhatsAppGateway, WhatsAppSession
from app.services import shop_settings
from app.services.order_email_service import rupees, tracking_link
from app.services.profit_service import india_today
from app.services.whatsapp_service import normalize_phone

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------- secrets
def _cipher() -> Fernet:
    digest = hashlib.sha256(f"whatsapp-gateway:{security.SECRET_KEY}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _seal(value: str) -> str:
    return _cipher().encrypt(value.encode()).decode()


def _open(value: Optional[str]) -> str:
    if not value:
        return ""
    try:
        return _cipher().decrypt(value.encode()).decode()
    except InvalidToken:
        logger.error("Saved WhatsApp tokens can no longer be read; enter them again")
        return ""


# -------------------------------------------------------------------- settings
def _view(row: Optional[WhatsAppGateway]) -> dict:
    has_db_token = bool(row and _open(row.access_token_enc))
    has_env = bool(settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_ID)
    return {
        "enabled": bool(row.enabled) if row else has_env,
        "phone_number_id": (row.phone_number_id if row else None)
        or (settings.WHATSAPP_PHONE_ID or None),
        "verify_token": (row.verify_token if row else None) or None,
        "has_access_token": has_db_token or bool(settings.WHATSAPP_TOKEN),
        "has_app_secret": bool(row and _open(row.app_secret_enc)),
        "using_env_fallback": bool(not row and has_env),
        "webhook_url": f"{settings.API_PUBLIC_URL.rstrip('/')}/public/whatsapp/webhook",
    }


def get_settings(db: Session) -> dict:
    return _view(db.get(WhatsAppGateway, 1))


def save_settings(db: Session, values: dict) -> dict:
    """Only what is sent changes; a blank secret keeps the saved one."""
    row = db.get(WhatsAppGateway, 1)
    if not row:
        row = WhatsAppGateway(id=1, enabled=False)
        db.add(row)

    if "phone_number_id" in values:
        row.phone_number_id = (values.get("phone_number_id") or "").strip() or None
    if "verify_token" in values:
        row.verify_token = (values.get("verify_token") or "").strip() or None

    token = (values.get("access_token") or "").strip()
    if token:
        row.access_token_enc = _seal(token)

    app_secret = (values.get("app_secret") or "").strip()
    if app_secret:
        row.app_secret_enc = _seal(app_secret)

    if "enabled" in values and values["enabled"] is not None:
        want = bool(values["enabled"])
        if want:
            effective_pid = row.phone_number_id or settings.WHATSAPP_PHONE_ID
            effective_tok = _open(row.access_token_enc) or settings.WHATSAPP_TOKEN
            if not effective_pid or not effective_tok:
                raise HTTPException(
                    422,
                    "Enter both Phone Number ID and Access Token before enabling the WhatsApp bot.",
                )
        row.enabled = want

    db.flush()
    return _view(row)


def active_credentials(db: Session) -> tuple[str, str, bool]:
    """Return (access_token, phone_number_id, enabled) preferring owner DB settings."""
    row = db.get(WhatsAppGateway, 1)
    if isinstance(row, WhatsAppGateway):
        if not row.enabled:
            return "", "", False
        tok = _open(row.access_token_enc) or settings.WHATSAPP_TOKEN or ""
        pid = row.phone_number_id or settings.WHATSAPP_PHONE_ID or ""
        return tok, pid, bool(tok and pid)
    tok = settings.WHATSAPP_TOKEN or ""
    pid = settings.WHATSAPP_PHONE_ID or ""
    return tok, pid, bool(tok and pid)


# --------------------------------------------------------- webhook verification
def verify_webhook(
    db: Session, mode: Optional[str], token: Optional[str], challenge: Optional[str]
) -> str:
    row = db.get(WhatsAppGateway, 1)
    expected = (row.verify_token if row else None) or ""
    if (
        mode == "subscribe"
        and expected
        and token
        and hmac.compare_digest(token, expected)
        and challenge is not None
    ):
        return challenge
    raise HTTPException(403, "Webhook verification failed")


def verify_signature(
    db: Session, raw_body: bytes, signature_header: Optional[str]
) -> None:
    row = db.get(WhatsAppGateway, 1)
    secret = _open(row.app_secret_enc) if row else ""
    if not secret:
        return
    if not signature_header or not signature_header.startswith("sha256="):
        raise HTTPException(403, "Missing WhatsApp signature")
    expected = (
        "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    )
    if not hmac.compare_digest(signature_header, expected):
        raise HTTPException(403, "Invalid WhatsApp signature")


# -------------------------------------------------------------- Meta Graph API
def _send_payload(token: str, phone_id: str, payload: dict) -> None:
    if not token or not phone_id:
        return
    url = f"{settings.WHATSAPP_API_URL.rstrip('/')}/{phone_id}/messages"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(url, json=payload, headers=headers)
            if resp.status_code >= 400:
                logger.warning(
                    "WhatsApp bot send error %s: %s", resp.status_code, resp.text
                )
    except Exception:
        logger.exception("WhatsApp bot send failed")


def _send_text(token: str, phone_id: str, to: str, body: str) -> None:
    _send_payload(
        token,
        phone_id,
        {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"preview_url": False, "body": body},
        },
    )


def _send_main_menu(token: str, phone_id: str, to: str) -> None:
    _send_payload(
        token,
        phone_id,
        {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "header": {"type": "text", "text": "Vriksha Studios"},
                "body": {
                    "text": (
                        "Namaskara! Welcome to Vriksha Studios.\n"
                        "Please choose an option below:"
                    )
                },
                "footer": {"text": "Reply 'menu' anytime to see this list again"},
                "action": {
                    "button": "Choose Service",
                    "sections": [
                        {
                            "title": "Services",
                            "rows": [
                                {
                                    "id": "track_order",
                                    "title": "Track My Order",
                                    "description": "Live stage, balance & payment link",
                                },
                                {
                                    "id": "custom_order",
                                    "title": "Request Custom Carving",
                                    "description": "Send dimensions or a reference photo",
                                },
                                {
                                    "id": "book_ready",
                                    "title": "Browse Ready Pieces",
                                    "description": "View & book available carvings",
                                },
                                {
                                    "id": "book_care",
                                    "title": "Polish / Restoration",
                                    "description": "Book wood care or repair service",
                                },
                                {
                                    "id": "talk_staff",
                                    "title": "Talk to Showroom",
                                    "description": "Get showroom phone & address",
                                },
                            ],
                        }
                    ],
                },
            },
        },
    )


# -------------------------------------------------------------- order helpers
def _next_order_number(db: Session) -> str:
    year = india_today().year
    last_no = db.execute(
        text(
            "INSERT INTO order_counters (year, last_no) "
            "SELECT :y, COALESCE(MAX(CAST(substring(order_number FROM '[0-9]+$') "
            "AS integer)), 0) + 1 FROM orders WHERE order_number ~ :pattern "
            "ON CONFLICT (year) DO UPDATE "
            "SET last_no = GREATEST(order_counters.last_no + 1, excluded.last_no) "
            "RETURNING last_no"
        ),
        {"y": year, "pattern": f"^ORD-{year}-[0-9]{{1,9}}$"},
    ).scalar_one()
    return f"ORD-{year}-{last_no:04d}"


def _find_or_create_customer(
    db: Session, phone: str, display_name: Optional[str] = None
) -> Customer:
    last10 = phone[-10:] if len(phone) >= 10 else phone
    candidates = db.query(Customer).filter(Customer.phone.ilike(f"%{last10}")).all()
    for c in candidates:
        if normalize_phone(c.phone) == phone:
            return c
    if candidates:
        return candidates[0]
    customer = Customer(
        name=(display_name or "").strip() or f"WhatsApp {last10}",
        phone=last10,
        customer_type="retail",
    )
    db.add(customer)
    db.flush()
    return customer


def _create_whatsapp_order(
    db: Session,
    phone: str,
    display_name: Optional[str],
    order_type: str,
    notes: str,
    estimated_amount: Decimal = Decimal("0.00"),
    custom_specs: Optional[dict] = None,
) -> Order:
    customer = _find_or_create_customer(db, phone, display_name)
    order = Order(
        order_number=_next_order_number(db),
        customer_id=customer.id,
        order_type=order_type,
        status="inquiry",
        estimated_amount=estimated_amount,
        advance_paid=Decimal("0.00"),
        final_amount=Decimal("0.00"),
        source="whatsapp",
        notes=notes,
        custom_specs=custom_specs,
    )
    db.add(order)
    db.flush()
    return order


# ----------------------------------------------------------- conversation flows
def _handle_track_order(db: Session, token: str, phone_id: str, phone: str) -> None:
    last10 = phone[-10:] if len(phone) >= 10 else phone
    customers = db.query(Customer).filter(Customer.phone.ilike(f"%{last10}")).all()
    cust_ids = [c.id for c in customers]
    if not cust_ids:
        _send_text(
            token,
            phone_id,
            phone,
            "No orders found for this phone number yet. Reply 'menu' to request a custom carving or browse ready pieces.",
        )
        return

    orders = (
        db.query(Order)
        .filter(Order.customer_id.in_(cust_ids))
        .order_by(desc(Order.created_at))
        .limit(3)
        .all()
    )
    if not orders:
        _send_text(
            token,
            phone_id,
            phone,
            "No orders found for this phone number yet. Reply 'menu' to get started.",
        )
        return

    lines = ["Your recent Vriksha Studios orders:"]
    for o in orders:
        total = Decimal(o.final_amount or 0) or Decimal(o.estimated_amount or 0)
        paid = Decimal(o.advance_paid or 0)
        due = max(Decimal("0.00"), total - paid)
        stage_row = (
            db.query(OrderProgressPhoto)
            .filter(OrderProgressPhoto.order_id == o.id)
            .order_by(desc(OrderProgressPhoto.created_at))
            .first()
        )
        stage_txt = f" | Stage: {stage_row.stage}" if stage_row else ""
        due_txt = f" | Due: {rupees(due)}" if due > 0 else ""
        lines.append(
            f"• {o.order_number} ({o.status}{stage_txt}{due_txt})\n  Track: {tracking_link(o.order_number)}"
        )
    lines.append("\nReply 'menu' for more options.")
    _send_text(token, phone_id, phone, "\n".join(lines))


def _handle_browse_ready(db: Session, token: str, phone_id: str, phone: str) -> None:
    items = (
        db.query(Item)
        .filter(
            Item.is_active.is_(True),
            Item.is_published.is_(True),
            Item.selling_price > 0,
        )
        .order_by(desc(Item.updated_at))
        .limit(8)
        .all()
    )
    if not items:
        _send_text(
            token,
            phone_id,
            phone,
            "Our ready-piece catalog is being updated. Reply 'menu' and choose 'Request Custom Carving' to enquire directly.",
        )
        return

    rows = [
        {
            "id": f"book_item:{it.id}",
            "title": (it.name or "Piece")[:24],
            "description": f"{rupees(it.selling_price)} • {(it.wood_type or 'Wood')[:30]}",
        }
        for it in items
    ]
    _send_payload(
        token,
        phone_id,
        {
            "messaging_product": "whatsapp",
            "to": phone,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "header": {"type": "text", "text": "Ready & Made-to-Order Pieces"},
                "body": {"text": "Select a piece below to book an enquiry order:"},
                "footer": {"text": "Reply 'menu' to go back"},
                "action": {
                    "button": "Select Piece",
                    "sections": [{"title": "Available Pieces", "rows": rows}],
                },
            },
        },
    )


def _handle_talk_staff(db: Session, token: str, phone_id: str, phone: str) -> None:
    pay_cfg = shop_settings.values(db, "payments")
    shop_cfg = shop_settings.values(db, "shop")
    call_phone = pay_cfg.get("pay_phone") or shop_cfg.get("whatsapp") or ""
    msg = "Our showroom team is happy to help!"
    if call_phone:
        msg += f"\nCall / WhatsApp: {call_phone}"
    msg += "\nReply 'menu' anytime to return to the main menu."
    _send_text(token, phone_id, phone, msg)


def _get_session(db: Session, phone: str) -> WhatsAppSession:
    sess = db.get(WhatsAppSession, phone)
    if not sess:
        sess = WhatsAppSession(phone=phone, state="MENU", context_json="{}")
        db.add(sess)
        db.flush()
    return sess


def _extract_input(msg: dict) -> tuple[str, str, Optional[str]]:
    """Return (kind, text_or_id, image_id)."""
    mtype = msg.get("type") or ""
    if mtype == "interactive":
        inter = msg.get("interactive") or {}
        if inter.get("type") == "list_reply":
            return "action", (inter.get("list_reply") or {}).get("id") or "", None
        if inter.get("type") == "button_reply":
            return "action", (inter.get("button_reply") or {}).get("id") or "", None
    if mtype == "image":
        img = msg.get("image") or {}
        return "image", (img.get("caption") or "").strip(), img.get("id")
    if mtype == "text":
        return "text", ((msg.get("text") or {}).get("body") or "").strip(), None
    return "other", "", None


def handle_webhook(db: Session, payload: dict) -> dict:
    """Process an incoming Meta WhatsApp Cloud API webhook payload."""
    token, phone_id, enabled = active_credentials(db)
    if not enabled:
        return {"ok": True, "ignored": "whatsapp_disabled"}

    handled = 0
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            contacts = {
                c.get("wa_id"): (c.get("profile") or {}).get("name")
                for c in (value.get("contacts") or [])
                if c.get("wa_id")
            }
            for msg in value.get("messages") or []:
                phone = normalize_phone(msg.get("from"))
                if not phone:
                    continue
                handled += 1
                display_name = contacts.get(msg.get("from")) or contacts.get(phone)
                kind, text_val, image_id = _extract_input(msg)
                sess = _get_session(db, phone)
                lower = text_val.lower().strip()

                if lower in {"hi", "hello", "hey", "menu", "start", "0", "cancel"}:
                    sess.state = "MENU"
                    sess.context_json = "{}"
                    sess.updated_at = datetime.now(timezone.utc)
                    _send_main_menu(token, phone_id, phone)
                    continue

                if kind == "action":
                    if text_val == "track_order":
                        sess.state = "MENU"
                        _handle_track_order(db, token, phone_id, phone)
                    elif text_val == "custom_order":
                        sess.state = "CUSTOM_DESC"
                        _send_text(
                            token,
                            phone_id,
                            phone,
                            "Please describe the carving or furniture you want (dimensions, wood type, and you can also send a reference photo right here).",
                        )
                    elif text_val == "book_ready":
                        sess.state = "MENU"
                        _handle_browse_ready(db, token, phone_id, phone)
                    elif text_val == "book_care":
                        sess.state = "CARE_DESC"
                        _send_text(
                            token,
                            phone_id,
                            phone,
                            "Please tell us which piece needs polishing or restoration and what work is needed.",
                        )
                    elif text_val == "talk_staff":
                        sess.state = "MENU"
                        _handle_talk_staff(db, token, phone_id, phone)
                    elif text_val.startswith("book_item:"):
                        item_id_str = text_val.split(":", 1)[1]
                        item = None
                        try:
                            item = db.get(Item, UUID(item_id_str))
                        except ValueError:
                            item = None
                        if not item:
                            _send_text(
                                token,
                                phone_id,
                                phone,
                                "That item is no longer available. Reply 'menu' to browse again.",
                            )
                        else:
                            order = _create_whatsapp_order(
                                db,
                                phone,
                                display_name,
                                order_type="ready_made",
                                notes=f"WhatsApp booking for {item.name} (SKU {item.sku})",
                                estimated_amount=Decimal(item.selling_price or 0),
                            )
                            _send_text(
                                token,
                                phone_id,
                                phone,
                                f"Booking received! Order {order.order_number} for {item.name} ({rupees(item.selling_price)}).\n"
                                f"Our team will confirm shortly.\nTrack: {tracking_link(order.order_number)}",
                            )
                        sess.state = "MENU"
                    continue

                if sess.state == "CUSTOM_DESC":
                    specs = {"whatsapp_image_id": image_id} if image_id else None
                    note = (
                        text_val
                        or "Custom carving enquiry with reference photo via WhatsApp"
                    )
                    order = _create_whatsapp_order(
                        db,
                        phone,
                        display_name,
                        order_type="custom",
                        notes=f"WhatsApp custom enquiry: {note}",
                        custom_specs=specs,
                    )
                    sess.state = "MENU"
                    sess.context_json = "{}"
                    _send_text(
                        token,
                        phone_id,
                        phone,
                        f"Thank you! We created your custom enquiry {order.order_number}.\n"
                        f"Our master artisan will review and share an estimate.\nTrack: {tracking_link(order.order_number)}",
                    )
                    continue

                if sess.state == "CARE_DESC":
                    note = text_val or "Wood polish / restoration request via WhatsApp"
                    order = _create_whatsapp_order(
                        db,
                        phone,
                        display_name,
                        order_type="custom",
                        notes=f"WhatsApp care/restoration request: {note}",
                    )
                    sess.state = "MENU"
                    sess.context_json = "{}"
                    _send_text(
                        token,
                        phone_id,
                        phone,
                        f"Restoration request logged as {order.order_number}.\n"
                        f"Track: {tracking_link(order.order_number)}\nReply 'menu' for more options.",
                    )
                    continue

                # Default fallback: show the interactive menu
                sess.state = "MENU"
                _send_main_menu(token, phone_id, phone)

    db.commit()
    return {"ok": True, "handled": handled}
