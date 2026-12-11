"""What to show next, and a shopper's older guest orders."""

import pytest

from app.core import ratelimit
from app.core.config import settings
from app.services import email_service
from tests.test_account_orders import make_item, shopper


@pytest.fixture(autouse=True)
def open_door(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(settings, "DELIVERY_PINCODES", [])
    monkeypatch.setattr(settings, "PUBLIC_RATE_LIMIT", 200)
    yield
    ratelimit.reset()


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(
        email_service,
        "send",
        lambda to, subject, body: sent.append((to, subject, body)),
    )
    return sent


CHECKOUT = {
    "name": "Asha Rao",
    "address": "12 Temple Road",
    "town": "Mysuru",
    "pincode": "570001",
    "pay_option": "on_delivery",
}


def guest_order(client, items, email, phone="9812345670"):
    got = client.post(
        "/public/checkout",
        json={
            **CHECKOUT,
            "phone": phone,
            "email": email,
            "items": [{"slug": i.slug, "quantity": 1} for i in items],
        },
    )
    assert got.status_code == 201, got.text
    return got.json()["order_number"]


def test_what_is_bought_together_comes_before_what_merely_looks_alike(client, db):
    seen = make_item(db, "Swing", wood_type="rosewood-x")
    alike = make_item(db, "Bench", wood_type="rosewood-x")
    partner = make_item(db, "Lamp", wood_type="brass-x")
    guest_order(client, [seen, partner], "someone@example.com")
    got = client.get(f"/public/recommendations?seen={seen.slug}&limit=2")
    assert got.status_code == 200, got.text
    slugs = [p["slug"] for p in got.json()]
    assert slugs[0] == partner.slug
    assert seen.slug not in slugs
    assert alike.slug in [
        p["slug"]
        for p in client.get(f"/public/recommendations?seen={seen.slug}&limit=12").json()
    ]


def test_a_new_visitor_still_gets_something(client, db):
    make_item(db, "Zz Pick")
    assert client.get("/public/recommendations").json()


def test_guest_orders_with_my_email_show_in_my_account(client, db, outbox):
    mine, other = make_item(db, "Door"), make_item(db, "Frame")
    headers, email = shopper(client, outbox)
    number = guest_order(client, [mine], email.upper())
    not_mine = guest_order(client, [other], "another@example.com")
    got = [
        o["order_number"] for o in client.get("/account/orders", headers=headers).json()
    ]
    assert number in got and not_mine not in got
    assert client.get(f"/account/orders/{number}", headers=headers).status_code == 200
    assert client.get(f"/account/orders/{not_mine}", headers=headers).status_code == 404
    picks = client.get("/account/recommendations?limit=12", headers=headers)
    assert picks.status_code == 200, picks.text
    assert mine.slug not in [p["slug"] for p in picks.json()]


def test_the_website_may_send_a_sign_in_from_the_browser():
    from app.main import app  # the middleware is added only when origins are set

    for m in app.user_middleware:
        if m.cls.__name__ == "CORSMiddleware":
            assert "Authorization" in m.kwargs["allow_headers"]
