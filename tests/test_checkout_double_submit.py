"""Pressing "Place order" twice makes one order, not two."""

import uuid
from decimal import Decimal

from app.core import ratelimit
from app.models.item import Item
from app.models.order import Order


def _order(db, **changes):
    uid = uuid.uuid4().hex[:8]
    db.add(
        Item(
            sku=f"D-{uid}",
            name=f"Bench {uid}",
            slug=f"bench-{uid}",
            selling_price=Decimal("100.00"),
            current_stock=10,
            is_published=True,
        )
    )
    db.commit()
    return {
        "name": "Meena",
        "phone": f"9{uuid.uuid4().int % 10**9:09d}",
        "address": "12 Temple Street",
        "town": "Mysuru",
        "pincode": "570001",
        "items": [{"slug": f"bench-{uid}", "quantity": 1}],
        **changes,
    }


def _count(db, number):
    return db.query(Order).filter(Order.order_number == number).count()


def test_the_same_order_sent_twice_is_one_order(client, db):
    ratelimit.reset()
    body = _order(db)
    first = client.post("/public/checkout", json=body)
    second = client.post("/public/checkout", json=body)
    assert first.status_code == second.status_code == 201
    assert second.json()["order_number"] == first.json()["order_number"]
    assert _count(db, first.json()["order_number"]) == 1


def test_a_different_quantity_is_a_new_order(client, db):
    ratelimit.reset()
    body = _order(db)
    first = client.post("/public/checkout", json=body)
    body["items"][0]["quantity"] = 2
    second = client.post("/public/checkout", json=body)
    assert second.json()["order_number"] != first.json()["order_number"]


def test_a_different_address_is_a_new_order(client, db):
    ratelimit.reset()
    body = _order(db)
    first = client.post("/public/checkout", json=body)
    second = client.post("/public/checkout", json={**body, "address": "9 Lake Road"})
    assert second.json()["order_number"] != first.json()["order_number"]
