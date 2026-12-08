"""
Online payments through Razorpay (docs/ONLINE_PAYMENTS.md).

The owner saves the account's keys once; both secrets are stored encrypted and never
sent back. A customer can pay only an order staff have confirmed. Nothing is written
on an order until Razorpay itself says the money was captured, whether we hear of it
from the customer's browser or from Razorpay's webhook, and it is written once.
"""

import base64
import hashlib
import hmac
import json
import logging
from decimal import Decimal
from typing import Optional
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import settings
from app.models.online_payment import OnlinePayment, PaymentGateway
from app.models.order import Order
from app.models.order_payment import OrderPayment
from app.models.sale import Sale
from app.models.sale_payment import paid_today
from app.services import order_email_service, public_service
from app.services.order_invoice_service import payment_status as invoice_status

logger = logging.getLogger(__name__)

API = "https://api.razorpay.com/v1"
METHOD = "razorpay"
MIN_AMOUNT = Decimal("100.00")  # or the whole balance, when that is smaller


# ----------------------------------------------------------------------- secrets
def _cipher() -> Fernet:
    # ponytail: tied to SECRET_KEY; if that ever changes, the owner enters the keys again
    digest = hashlib.sha256(f"payment-gateway:{security.SECRET_KEY}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _seal(value: str) -> str:
    return _cipher().encrypt(value.encode()).decode()


def _open(value: Optional[str]) -> str:
    if not value:
        return ""
    try:
        return _cipher().decrypt(value.encode()).decode()
    except InvalidToken:
        logger.error("Saved Razorpay keys can no longer be read; enter them again")
        return ""


def _sign(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


# ------------------------------------------------------------------- Razorpay API
def _call(method: str, path: str, key_id: str, secret: str, body=None) -> dict:
    try:
        r = httpx.request(
            method, f"{API}{path}", json=body, auth=(key_id, secret), timeout=10.0
        )
    except httpx.HTTPError as e:
        logger.warning("Razorpay %s: %s", path, type(e).__name__)
        raise HTTPException(
            502, "Could not reach Razorpay. Please try again."
        ) from None
    if r.status_code == 401:
        raise HTTPException(502, "Razorpay did not accept the saved keys")
    if not r.is_success:
        logger.warning("Razorpay %s: HTTP %s", path, r.status_code)
        raise HTTPException(502, "Razorpay refused the request. Please try again.")
    return r.json()


# ---------------------------------------------------------------------- settings
def _view(row: Optional[PaymentGateway]) -> dict:
    key_id = (row.key_id if row else None) or ""
    return {
        "enabled": bool(row and row.enabled),
        "key_id": key_id or None,
        "has_key_secret": bool(row and _open(row.key_secret_enc)),
        "has_webhook_secret": bool(row and _open(row.webhook_secret_enc)),
        "test_mode": key_id.startswith("rzp_test_"),
        "webhook_url": f"{settings.API_PUBLIC_URL}/public/razorpay/webhook",
    }


def get_settings(db: Session) -> dict:
    return _view(db.get(PaymentGateway, 1))


def save_settings(db: Session, values: dict) -> dict:
    """Only what is sent changes; a blank secret keeps the saved one."""
    row = db.get(PaymentGateway, 1)
    if not row:
        row = PaymentGateway(id=1, enabled=False)
        db.add(row)
    key_id = (values.get("key_id") or "").strip()
    secret = (values.get("key_secret") or "").strip()
    hook = (values.get("webhook_secret") or "").strip()
    if key_id and key_id != row.key_id and not secret:
        raise HTTPException(422, "Enter the Key Secret that goes with this Key Id")
    if secret:
        key_id = key_id or row.key_id
        if not key_id:
            raise HTTPException(422, "Enter the Key Id as well")
        _call("GET", "/orders?count=1", key_id, secret)  # refuses wrong keys now
        row.key_id, row.key_secret_enc = key_id, _seal(secret)
    if hook:
        row.webhook_secret_enc = _seal(hook)
    if values.get("enabled") is not None:
        row.enabled = values["enabled"]
    if row.enabled and not (
        row.key_id and _open(row.key_secret_enc) and _open(row.webhook_secret_enc)
    ):
        raise HTTPException(
            422,
            "To accept online payments, save the Key Id, Key Secret and Webhook Secret",
        )
    db.flush()
    return _view(row)


def _gateway(db: Session) -> Optional[PaymentGateway]:
    """The saved account when online payments are on and usable, else None."""
    row = db.get(PaymentGateway, 1)
    if row and row.enabled and row.key_id and _open(row.key_secret_enc):
        return row
    return None


# ------------------------------------------------------------------------ paying
def can_pay(db: Session, status: str, balance_due: Decimal) -> bool:
    return (
        status in public_service.PAY_STATUSES
        and balance_due > 0
        and _gateway(db) is not None
    )


def start(db: Session, order_number: str, phone: str, amount: Optional[Decimal]):
    """Open a Razorpay order for part or all of what is still due."""
    order = public_service.find_order(db, order_number, phone)
    shown = public_service.to_public_order(order)
    row = _gateway(db)
    if not row or not can_pay(db, shown.status, shown.balance_due):
        raise HTTPException(409, "This order cannot be paid online right now")
    due = Decimal(shown.balance_due)
    amount = Decimal(amount if amount is not None else due).quantize(Decimal("0.01"))
    if not min(MIN_AMOUNT, due) <= amount <= due:
        raise HTTPException(
            400, f"Pay between Rs {min(MIN_AMOUNT, due)} and Rs {due} on this order"
        )
    paise = int(amount * 100)
    made = _call(
        "POST",
        "/orders",
        row.key_id,
        _open(row.key_secret_enc),
        {"amount": paise, "currency": "INR", "receipt": shown.order_number},
    )
    db.add(OnlinePayment(gateway_order_id=made["id"], order_id=order.id, amount=amount))
    db.commit()
    return {
        "key_id": row.key_id,
        "gateway_order_id": made["id"],
        "amount_paise": paise,
        "order_number": shown.order_number,
    }


def settle(
    db: Session,
    gateway_order_id: str,
    payment_id: str,
    background: Optional[BackgroundTasks] = None,
) -> bool:
    """
    Put a captured payment on its order. True once it is there (now or already).
    False when the order is not one of ours or the money has not been taken.
    """
    attempt = (
        db.query(OnlinePayment)
        .filter(OnlinePayment.gateway_order_id == gateway_order_id)
        .with_for_update()
        .first()
    )
    if not attempt:
        return False
    if attempt.payment_id:
        return True
    row = db.get(PaymentGateway, 1)  # still settles if payments were just switched off
    key_id, secret = row.key_id, _open(row.key_secret_enc)
    paid = _call("GET", f"/payments/{payment_id}", key_id, secret)
    paise = int(attempt.amount * 100)
    if paid.get("order_id") != gateway_order_id or paid.get("amount") != paise:
        logger.warning("Razorpay payment does not match its order")
        return False
    if paid.get("status") == "authorized":  # account not set to capture by itself
        paid = _call(
            "POST",
            f"/payments/{payment_id}/capture",
            key_id,
            secret,
            {"amount": paise, "currency": "INR"},
        )
    if paid.get("status") != "captured":
        return False

    order = db.query(Order).filter(Order.id == attempt.order_id).with_for_update().one()
    before = Decimal(order.advance_paid or 0)
    total = Decimal(public_service.to_public_order(order).total)
    note = "Paid online"
    # the money has arrived, so it is recorded even when it should not have been taken
    if order.status == "cancelled":
        note = "Paid online AFTER the order was cancelled: refund in Razorpay"
    elif total > 0 and before + attempt.amount > total:
        note = "Paid online, MORE than was due: refund the extra in Razorpay"
    entry = OrderPayment(
        id=uuid4(),
        order_id=order.id,
        amount=attempt.amount,
        method=METHOD,
        reference=payment_id,
        note=note,
        paid_on=paid_today(),
    )
    db.add(entry)
    order.advance_paid = before + attempt.amount
    if order.sale_id:
        sale = db.get(Sale, order.sale_id)
        sale.payment_status = invoice_status(order.advance_paid, sale.total_amount)
        sale.payment_method = METHOD
    attempt.payment_id = payment_id
    db.commit()
    logger.info("Online payment recorded on order %s", order.order_number)
    order_email_service.notify(background, order, "payment_received", entry.id)
    return True


def confirm(
    db: Session,
    order_number: str,
    phone: str,
    gateway_order_id: str,
    payment_id: str,
    signature: str,
    background: Optional[BackgroundTasks] = None,
):
    """What the customer's browser sends back after paying."""
    order = public_service.find_order(db, order_number, phone)
    attempt = (
        db.query(OnlinePayment)
        .filter(
            OnlinePayment.gateway_order_id == gateway_order_id,
            OnlinePayment.order_id == order.id,
        )
        .first()
    )
    row = db.get(PaymentGateway, 1)
    secret = _open(row.key_secret_enc) if row else ""
    expected = _sign(secret, f"{gateway_order_id}|{payment_id}".encode())
    if not (attempt and secret and hmac.compare_digest(expected, signature)):
        raise HTTPException(400, "This payment could not be verified")
    if not settle(db, gateway_order_id, payment_id, background):
        raise HTTPException(409, "Razorpay has not confirmed this payment yet")
    db.refresh(order)
    return show(db, order)


def show(db: Session, order: Order):
    shown = public_service.to_public_order(order)
    shown.online_payment = can_pay(db, shown.status, shown.balance_due)
    return shown


def webhook(
    db: Session,
    raw: bytes,
    signature: str,
    background: Optional[BackgroundTasks] = None,
) -> None:
    """Razorpay telling us itself, for when the customer's browser never comes back."""
    row = db.get(PaymentGateway, 1)
    secret = _open(row.webhook_secret_enc) if row else ""
    if not secret or not hmac.compare_digest(
        _sign(secret, raw).encode(), signature.encode()
    ):
        raise HTTPException(400, "Bad signature")
    try:
        event = json.loads(raw)
        if event["event"] not in ("payment.authorized", "payment.captured"):
            return
        entity = event["payload"]["payment"]["entity"]
        gateway_order_id, payment_id = entity["order_id"], entity["id"]
    except (ValueError, KeyError, TypeError):
        return
    if gateway_order_id:
        settle(db, gateway_order_id, payment_id, background)
