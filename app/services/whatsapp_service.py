"""
WhatsApp notifications for customer orders (Meta WhatsApp Cloud API).

Runs in BackgroundTasks just like order_email_service: never blocks or raises
into checkout, status transitions, or payment recording. When WHATSAPP_TOKEN or
WHATSAPP_PHONE_ID is empty, notifications are skipped cleanly.
"""

import logging
import re
import uuid
from contextvars import ContextVar
from decimal import Decimal
from typing import Optional

import httpx
from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.customer import Customer
from app.models.order import Order
from app.models.order_payment import OrderPayment
from app.services.order_email_service import rupees, tracking_link

logger = logging.getLogger(__name__)


def normalize_phone(phone: Optional[str]) -> Optional[str]:
    """Return E.164 digits without '+', defaulting 10-digit Indian numbers to 91."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10 and digits[0] in "6789":
        return f"91{digits}"
    if 11 <= len(digits) <= 15:
        return digits
    return None


def _message_text(
    order: Order, kind: str, payment: Optional[OrderPayment] = None
) -> Optional[str]:
    url = tracking_link(order.order_number)
    total = Decimal(order.final_amount or 0) or Decimal(order.estimated_amount or 0)
    paid = Decimal(order.advance_paid or 0)
    due = max(Decimal("0.00"), total - paid)

    if kind == "order_received":
        return (
            f"Vriksha Studios: Thank you! We received your order {order.order_number}. "
            f"We will confirm price and timeline soon. Track: {url}"
        )
    if kind == "order_confirmed":
        parts = [f"Vriksha Studios: Your order {order.order_number} is confirmed."]
        if total > 0:
            parts.append(f"Total: {rupees(total)}.")
        if due > 0:
            parts.append(f"Balance due: {rupees(due)}.")
        parts.append(f"Track & pay online: {url}")
        return " ".join(parts)
    if kind == "payment_received":
        amt = rupees(payment.amount) if payment else ""
        parts = [
            f"Vriksha Studios: Payment {amt} received for order {order.order_number}.".strip()
        ]
        if due > 0:
            parts.append(f"Balance due: {rupees(due)}.")
        else:
            parts.append("Paid in full.")
        parts.append(f"Track: {url}")
        return " ".join(parts)
    if kind == "order_ready":
        parts = [
            f"Vriksha Studios: Good news! Your order {order.order_number} is ready for dispatch/pickup."
        ]
        if due > 0:
            parts.append(f"Balance due: {rupees(due)}. Pay or track: {url}")
        else:
            parts.append(f"Track: {url}")
        return " ".join(parts)
    return None


def _template_for(kind: str) -> Optional[str]:
    if kind == "order_confirmed":
        return settings.WHATSAPP_TEMPLATE_ORDER_CONFIRMED or None
    if kind == "payment_received":
        return settings.WHATSAPP_TEMPLATE_PAYMENT or None
    if kind == "order_ready":
        return settings.WHATSAPP_TEMPLATE_READY or None
    return None


_creds_override: ContextVar[Optional[tuple[str, str]]] = ContextVar(
    "wa_creds_override", default=None
)


def _post_whatsapp(
    to_digits: str,
    body: str,
    template_name: Optional[str] = None,
    template_params: Optional[list] = None,
) -> None:
    override = _creds_override.get()
    tok = (override[0] if override else None) or settings.WHATSAPP_TOKEN
    pid = (override[1] if override else None) or settings.WHATSAPP_PHONE_ID
    if not tok or not pid:
        return
    url = f"{settings.WHATSAPP_API_URL.rstrip('/')}/{pid}/messages"
    if template_name:
        payload = {
            "messaging_product": "whatsapp",
            "to": to_digits,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": settings.WHATSAPP_TEMPLATE_LANG or "en"},
                "components": [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": str(p)}
                            for p in (template_params or [])
                        ],
                    }
                ],
            },
        }
    else:
        payload = {
            "messaging_product": "whatsapp",
            "to": to_digits,
            "type": "text",
            "text": {"preview_url": False, "body": body},
        }
    headers = {
        "Authorization": f"Bearer {tok}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            logger.warning(
                "WhatsApp API error %s for %s: %s",
                resp.status_code,
                to_digits,
                resp.text,
            )


def notify(
    background: Optional[BackgroundTasks],
    order: Order,
    kind: str,
    payment_id: Optional[uuid.UUID] = None,
) -> None:
    """Queue a WhatsApp notification in the background. Never raises, never blocks."""
    try:
        if background is None:
            return
        background.add_task(send, order.id, kind, payment_id)
    except Exception:
        logger.exception("could not queue %s whatsapp notification", kind)


def send(
    order_id: uuid.UUID, kind: str, payment_id: Optional[uuid.UUID] = None
) -> None:
    """Send one WhatsApp message in its own DB session; swallows and logs errors."""
    try:
        with SessionLocal() as db:
            _send(db, order_id, kind, payment_id)
    except Exception:
        logger.exception("whatsapp %s for order %s crashed", kind, order_id)


def _send(
    db: Session,
    order_id: uuid.UUID,
    kind: str,
    payment_id: Optional[uuid.UUID] = None,
) -> None:
    from app.services import shop_settings, whatsapp_bot_service

    token, phone_id, enabled = whatsapp_bot_service.active_credentials(db)
    if not enabled:
        return
    alerts_cfg = shop_settings.values(db, "alerts")
    if not alerts_cfg.get("whatsapp_notifications_enabled", True):
        return
    order = db.get(Order, order_id)
    if not order or not order.customer_id:
        return
    customer = db.get(Customer, order.customer_id)
    to_digits = normalize_phone(customer.phone if customer else None)
    if not to_digits:
        return
    payment = db.get(OrderPayment, payment_id) if payment_id else None
    body = _message_text(order, kind, payment)
    if not body:
        return
    use_templates = bool(alerts_cfg.get("whatsapp_use_templates", False))
    tpl = _template_for(kind) if use_templates else None
    reset_tok = _creds_override.set((token, phone_id))
    try:
        if tpl:
            params = [order.order_number]
            if payment is not None:
                params.append(rupees(payment.amount))
            _post_whatsapp(to_digits, body, template_name=tpl, template_params=params)
        else:
            _post_whatsapp(to_digits, body)
    finally:
        _creds_override.reset(reset_tok)
