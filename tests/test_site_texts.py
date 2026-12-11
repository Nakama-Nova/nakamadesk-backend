"""Words on the website that the owner changes from the desktop app."""

import pytest

from app.core import ratelimit
from app.core.config import settings


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(settings, "PUBLIC_RATE_LIMIT", 100)
    yield
    ratelimit.reset()


def value(rows, key):
    return next(r for r in rows if r["key"] == key)["value"]


def test_change_a_text_and_go_back(auth_client):
    r = auth_client.put("/site/texts/home.headline", json={"value": " New teak beds "})
    assert r.status_code == 200 and value(r.json(), "home.headline") == "New teak beds"
    assert auth_client.get("/public/texts").json()["home.headline"] == "New teak beds"

    original = next(x for x in r.json() if x["key"] == "home.headline")["original"]
    r = auth_client.put("/site/texts/home.headline", json={"value": original})
    assert value(r.json(), "home.headline") is None
    assert "home.headline" not in auth_client.get("/public/texts").json()


def test_unknown_and_too_long_are_refused(auth_client):
    assert auth_client.put("/site/texts/nope", json={"value": "x"}).status_code == 404
    long = {"value": "x" * 200}
    assert auth_client.put("/site/texts/home.headline", json=long).status_code == 422


def test_staff_without_the_right_cannot_change(sales_client):
    r = sales_client.put("/site/texts/home.headline", json={"value": "Hello there"})
    assert r.status_code == 403
