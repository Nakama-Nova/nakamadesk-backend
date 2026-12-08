"""Razorpay: keys are write-only, money is recorded only when Razorpay says it came."""

import hashlib
import hmac
import json
import uuid

import pytest

from app.core import ratelimit
from app.core.config import settings
from app.models.activity import ActivityLog
from app.models.online_payment import PaymentGateway
from app.services import razorpay_service
from tests.test_public_api import PHONE, checkout_body, make_item

PAY_ID = f"pay_{uuid.uuid4().hex[:12]}"
KEY_ID, SECRET, HOOK = "rzp_test_abc123", "test-key-secret", "test-hook-secret"
KEYS = {"key_id": KEY_ID, "key_secret": SECRET, "webhook_secret": HOOK}


@pytest.fixture(autouse=True)
def own_payment_number():
    global PAY_ID
    PAY_ID = f"pay_{uuid.uuid4().hex[:12]}"


class Answer:
    def __init__(self, body, status=200):
        self.status_code, self.is_success, self._body = status, status < 400, body

    def json(self):
        return self._body


class FakeRazorpay:
    def __init__(self):
        self.orders, self.payments, self.captures = {}, {}, 0

    def __call__(self, method, url, json=None, auth=None, timeout=None):
        path = url.removeprefix(razorpay_service.API)
        if auth != (KEY_ID, SECRET):
            return Answer({}, 401)
        if path == "/orders?count=1":
            return Answer({"items": []})
        if path == "/orders":
            made = f"order_{uuid.uuid4().hex[:12]}"
            self.orders[made] = json["amount"]
            return Answer({"id": made})
        payment_id = path.split("/")[2]
        if path.endswith("/capture"):
            self.captures += 1
            self.payments[payment_id]["status"] = "captured"
        return Answer(self.payments[payment_id])

    def pay(self, order_id, payment_id=None, status="captured"):
        payment_id = payment_id or PAY_ID
        self.payments[payment_id] = {
            "id": payment_id,
            "order_id": order_id,
            "amount": self.orders[order_id],
            "status": status,
        }


@pytest.fixture
def razorpay(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(settings, "PUBLIC_RATE_LIMIT", 100)
    monkeypatch.setattr(settings, "DELIVERY_PINCODES", [])
    fake = FakeRazorpay()
    monkeypatch.setattr(razorpay_service.httpx, "request", fake)
    yield fake
    ratelimit.reset()


def switch_on(client):
    r = client.put("/online-payments/settings", json={**KEYS, "enabled": True})
    assert r.status_code == 200, r.text


def confirmed_order(client):
    item = make_item(client)
    number = client.post("/public/checkout", json=checkout_body(item["slug"]))
    number = number.json()["order_number"]
    order = next(
        o for o in client.get("/orders/").json() if o["order_number"] == number
    )
    r = client.patch(f"/orders/{order['id']}/status", json={"status": "confirmed"})
    assert r.status_code == 200, r.text
    return order["id"], number


def start(client, number, **body):
    return client.post(f"/public/orders/{number}/pay", json={"phone": PHONE, **body})


def confirm(client, number, order_id, payment_id=None, secret=SECRET):
    payment_id = payment_id or PAY_ID
    sign = hmac.new(secret.encode(), f"{order_id}|{payment_id}".encode(), "sha256")
    return client.post(
        f"/public/orders/{number}/pay/confirm",
        json={
            "phone": PHONE,
            "gateway_order_id": order_id,
            "payment_id": payment_id,
            "signature": sign.hexdigest(),
        },
    )


def hook(client, order_id, payment_id=None, secret=HOOK, event="payment.captured"):
    payment_id = payment_id or PAY_ID
    raw = json.dumps(
        {
            "event": event,
            "payload": {
                "payment": {"entity": {"id": payment_id, "order_id": order_id}}
            },
        }
    ).encode()
    return client.post(
        "/public/razorpay/webhook",
        content=raw,
        headers={
            "x-razorpay-signature": hmac.new(
                secret.encode(), raw, hashlib.sha256
            ).hexdigest()
        },
    )


def payments(client, order_id):
    return client.get(f"/orders/{order_id}").json()["payments"]


def test_secrets_are_encrypted_never_returned_and_not_logged(auth_client, db, razorpay):
    r = auth_client.put("/online-payments/settings", json={"enabled": True})
    assert r.status_code == 422
    wrong = {**KEYS, "key_secret": "nope"}
    assert auth_client.put("/online-payments/settings", json=wrong).status_code == 502
    switch_on(auth_client)
    seen = auth_client.get("/online-payments/settings")
    assert seen.json()["test_mode"] and seen.json()["has_key_secret"]
    assert SECRET not in seen.text and HOOK not in seen.text
    row = db.get(PaymentGateway, 1)
    assert SECRET not in row.key_secret_enc and HOOK not in row.webhook_secret_enc
    logged = json.dumps([a.details for a in db.query(ActivityLog)], default=str)
    assert SECRET not in logged and HOOK not in logged
    off = auth_client.put("/online-payments/settings", json={"enabled": False})
    assert off.json()["has_key_secret"] and not off.json()["enabled"]


def test_only_the_owner_can_see_or_change_the_keys(manager_client, razorpay):
    assert manager_client.get("/online-payments/settings").status_code == 403
    r = manager_client.put("/online-payments/settings", json=KEYS)
    assert r.status_code == 403


def test_a_confirmed_order_is_paid_in_parts_and_recorded_once(auth_client, razorpay):
    order_id, number = confirmed_order(auth_client)
    track = f"/public/orders/{number}?phone={PHONE}"
    assert not auth_client.get(track).json()["online_payment"]  # not switched on
    assert start(auth_client, number).status_code == 409
    switch_on(auth_client)
    due = auth_client.get(track).json()
    assert due["online_payment"]
    assert start(auth_client, number, amount="50").status_code == 400
    assert start(auth_client, number, amount="999999").status_code == 400

    made = start(auth_client, number, amount="5000").json()
    assert made["amount_paise"] == 500000 and made["key_id"] == KEY_ID
    gateway_order = made["gateway_order_id"]
    razorpay.pay(gateway_order, status="authorized")
    assert confirm(auth_client, number, gateway_order, secret="x").status_code == 400
    assert payments(auth_client, order_id) == []

    r = confirm(auth_client, number, gateway_order)
    assert r.status_code == 200, r.text
    assert r.json()["advance_paid"] == "5000.00" and razorpay.captures == 1
    assert confirm(auth_client, number, gateway_order).status_code == 200
    assert hook(auth_client, gateway_order).status_code == 200
    (paid,) = payments(auth_client, order_id)
    assert paid["method"] == "razorpay" and paid["reference"] == PAY_ID
    edit = auth_client.patch(
        f"/orders/{order_id}/payments/{paid['id']}", json={"amount": "1"}
    )
    assert edit.status_code == 409


def test_the_webhook_records_a_payment_the_browser_never_reported(
    auth_client, razorpay
):
    switch_on(auth_client)
    order_id, number = confirmed_order(auth_client)
    gateway_order = start(auth_client, number).json()["gateway_order_id"]
    razorpay.pay(gateway_order, status="failed")
    assert hook(auth_client, gateway_order).status_code == 200
    razorpay.pay(gateway_order)
    assert hook(auth_client, gateway_order, secret="forged").status_code == 400
    assert payments(auth_client, order_id) == []
    assert hook(auth_client, gateway_order).status_code == 200
    (paid,) = payments(auth_client, order_id)
    assert paid["amount"] == "18500.00"
    track = auth_client.get(f"/public/orders/{number}?phone={PHONE}").json()
    assert track["balance_due"] == "0.00" and not track["online_payment"]


def test_a_draft_order_cannot_be_paid(auth_client, razorpay):
    switch_on(auth_client)
    item = make_item(auth_client)
    number = auth_client.post(
        "/public/checkout", json=checkout_body(item["slug"])
    ).json()["order_number"]
    assert start(auth_client, number).status_code == 409
