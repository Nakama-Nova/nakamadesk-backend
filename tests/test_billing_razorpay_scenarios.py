"""
Scenario tests for Razorpay checkout/counter flows and SSRF-safe webhook dispatch.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import socket
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.models.online_payment import OnlinePayment, PaymentGateway
from app.services import razorpay_service, webhook_service


def _rzp_sig(secret: str, payload: bytes) -> str:
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


# ---------------------------------------------------------------------------
# 1. Webhook SSRF & Dispatch Scenarios
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://example.com/hook",
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://my-service.internal/hook",
        "ftp://example.com/hook",
        "",
    ],
)
def test_webhook_rejects_unsafe_urls(bad_url: str):
    with pytest.raises(ValueError):
        webhook_service.validate_webhook_url(bad_url)


def test_webhook_rejects_dns_resolving_to_private_ip():
    fake_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.12", 443))]
    with patch(
        "app.services.webhook_service.socket.getaddrinfo", return_value=fake_info
    ):
        with pytest.raises(ValueError, match="non-public IP"):
            webhook_service.validate_webhook_url("https://hooks.example.com/vriksha")


def test_webhook_accepts_public_https_and_queues_background(db):
    fake_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    plugins = {
        "webhook_url": "https://hooks.example.com/vriksha",
        "notify_on_order": True,
        "notify_on_enquiry": False,
    }

    bg = BackgroundTasks()
    with (
        patch(
            "app.services.webhook_service.site_builder.get_plugins",
            return_value=plugins,
        ),
        patch(
            "app.services.webhook_service.socket.getaddrinfo", return_value=fake_info
        ),
    ):
        queued_order = webhook_service.notify_public_event(
            db, "order.created", {"order_number": "ORD-101"}, background=bg
        )
        queued_enquiry = webhook_service.notify_public_event(
            db, "enquiry.created", {"order_number": "ENQ-101"}, background=bg
        )

    assert queued_order is True
    assert queued_enquiry is False
    assert len(bg.tasks) == 1


# ---------------------------------------------------------------------------
# 2. Razorpay Webhook & Counter POS Scenarios
# ---------------------------------------------------------------------------


def test_razorpay_webhook_rejects_invalid_signature(db):
    db.query(PaymentGateway).delete()
    db.add(
        PaymentGateway(
            id=1,
            key_id="rzp_test_123",
            key_secret_enc=razorpay_service._seal("sec_test_123"),
            webhook_secret_enc=razorpay_service._seal("whsec_test_123"),
            enabled=True,
        )
    )
    db.commit()

    body = json.dumps(
        {
            "event": "payment.captured",
            "payload": {"payment": {"entity": {"order_id": "order_1", "id": "pay_1"}}},
        }
    ).encode()

    try:
        with pytest.raises(HTTPException) as exc:
            razorpay_service.webhook(db, body, "bad_signature")
        assert exc.value.status_code == 400
    finally:
        db.query(PaymentGateway).delete()
        db.commit()


def test_razorpay_counter_missing_gateway_raises_409(db):
    db.query(PaymentGateway).delete()
    attempt = OnlinePayment(
        gateway_order_id=f"plink_{uuid4().hex[:10]}",
        amount=Decimal("450.00"),
        created_by=uuid4(),
    )
    db.add(attempt)
    db.commit()

    try:
        with pytest.raises(HTTPException) as exc_status:
            razorpay_service.counter_status(db, attempt.id)
        assert exc_status.value.status_code == 409

        with pytest.raises(HTTPException) as exc_cancel:
            razorpay_service.counter_cancel(db, attempt.id)
        assert exc_cancel.value.status_code == 409
    finally:
        db.query(OnlinePayment).filter(OnlinePayment.id == attempt.id).delete()
        db.commit()


def test_razorpay_counter_status_marks_paid_on_exact_paise_match(db):
    db.query(PaymentGateway).delete()
    db.add(
        PaymentGateway(
            id=1,
            key_id="rzp_test_123",
            key_secret_enc=razorpay_service._seal("sec_test_123"),
            webhook_secret_enc=razorpay_service._seal("whsec_test_123"),
            enabled=True,
        )
    )
    attempt = OnlinePayment(
        gateway_order_id=f"plink_{uuid4().hex[:10]}",
        amount=Decimal("199.95"),
        created_by=uuid4(),
    )
    db.add(attempt)
    db.commit()

    fake_link = {
        "status": "paid",
        "amount_paid": 19995,
        "short_url": "https://rzp.io/i/test123",
        "payments": [{"payment_id": "pay_exact_123", "status": "captured"}],
    }
    try:
        with patch("app.services.razorpay_service._call", return_value=fake_link):
            view = razorpay_service.counter_status(db, attempt.id)

        assert view["paid"] is True
        assert view["payment_id"] == "pay_exact_123"
    finally:
        db.query(OnlinePayment).filter(OnlinePayment.id == attempt.id).delete()
        db.query(PaymentGateway).delete()
        db.commit()
