"""The website cache: answers are reused, and any change the website shows drops them."""

import uuid
from decimal import Decimal

import pytest

from app.core import cache
from app.models.item import Item


class FakeRedis:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.data[key] = value

    def incr(self, key):
        self.data[key] = int(self.data.get(key, 0)) + 1


class DeadRedis:
    def __getattr__(self, _name):
        def fail(*_args, **_kwargs):
            raise ConnectionError("redis is down")

        return fail


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(cache, "_client", fake)
    return fake


def _product(db):
    uid = uuid.uuid4().hex[:8]
    item = Item(
        sku=f"C-{uid}",
        name=f"Cached chair {uid}",
        slug=f"cached-chair-{uid}",
        selling_price=Decimal("100.00"),
        current_stock=1,
        is_published=True,
    )
    db.add(item)
    db.commit()
    return item


def test_second_read_comes_from_the_cache(client, db, redis):
    item = _product(db)
    first = client.get(f"/public/catalog/{item.slug}")
    second = client.get(f"/public/catalog/{item.slug}")
    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"
    assert second.json() == first.json()


def test_saving_a_product_drops_the_cached_answer(client, db, redis):
    item = _product(db)
    client.get(f"/public/catalog/{item.slug}")
    item.selling_price = Decimal("250.00")
    db.commit()
    after = client.get(f"/public/catalog/{item.slug}")
    assert after.headers["X-Cache"] == "MISS"
    assert Decimal(str(after.json()["price"])) == Decimal("250.00")


def test_bulk_update_drops_it_too(client, db, redis):
    item = _product(db)
    client.get(f"/public/catalog/{item.slug}")
    db.query(Item).filter(Item.id == item.id).update({"current_stock": 0})
    db.commit()
    after = client.get(f"/public/catalog/{item.slug}")
    assert after.json()["in_stock"] is False


def test_errors_are_not_cached(client, redis):
    assert client.get("/public/catalog/no-such-thing").status_code == 404
    assert "X-Cache" not in client.get("/public/catalog/no-such-thing").headers


def test_staff_routes_are_never_cached(auth_client, redis):
    assert "X-Cache" not in auth_client.get("/items/").headers


def test_site_still_works_when_redis_is_down(client, db, monkeypatch):
    monkeypatch.setattr(cache, "_client", DeadRedis())
    item = _product(db)  # clearing fails quietly
    assert client.get(f"/public/catalog/{item.slug}").status_code == 200
