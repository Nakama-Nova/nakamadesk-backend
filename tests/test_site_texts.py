"""Words on the website: saved as a draft, previewed, then published."""

import io
from urllib.parse import parse_qs, urlparse

import pytest
from PIL import Image

from app.core import ratelimit
from app.core.config import settings

URL = "/site/texts/home.headline"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(settings, "PUBLIC_RATE_LIMIT", 100)
    yield
    ratelimit.reset()


def row(response):
    assert response.status_code == 200, response.text
    return next(r for r in response.json() if r["key"] == "home.headline")


def seen(c, **params):
    return c.get("/public/texts", params=params).json().get("home.headline")


def test_draft_then_preview_then_publish(auth_client):
    c = auth_client
    assert (
        row(c.put(URL, json={"value": " New teak beds "}))["draft"] == "New teak beds"
    )
    assert seen(c) is None  # visitors still see the original

    link = c.post("/site/texts/preview-link").json()["url"]
    key = parse_qs(urlparse(link).query)["t"][0]
    assert seen(c, preview=key) == "New teak beds"
    assert c.get("/public/texts", params={"preview": "wrong"}).status_code == 401

    published = row(c.post("/site/texts/publish"))
    assert published["value"] == "New teak beds" and published["draft"] is None
    assert seen(c) == "New teak beds"

    # going back to the original is a draft too
    assert row(c.put(URL, json={"value": None}))["draft"] == ""
    assert seen(c) == "New teak beds" and seen(c, preview=key) is None
    assert row(c.post("/site/texts/publish"))["value"] is None
    assert seen(c) is None
    c.post("/site/texts/discard")


def test_throwing_drafts_away(auth_client):
    auth_client.put(URL, json={"value": "Not this one"})
    assert row(auth_client.post("/site/texts/discard"))["draft"] is None


def test_unknown_and_too_long_are_refused(auth_client):
    assert auth_client.put("/site/texts/nope", json={"value": "x"}).status_code == 404
    assert auth_client.put(URL, json={"value": "x" * 200}).status_code == 422


def test_staff_without_the_right_cannot_change(sales_client):
    assert sales_client.put(URL, json={"value": "Hello there"}).status_code == 403
    assert sales_client.post("/site/texts/publish").status_code == 403


def test_a_photo_is_uploaded_previewed_then_published(
    auth_client, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path))
    buf = io.BytesIO()
    Image.new("RGB", (40, 60), "brown").save(buf, "PNG")
    png = {"file": ("a.png", buf.getvalue(), "image/png")}

    rows = auth_client.post("/site/texts/photo.hero_left/picture", files=png).json()
    url = next(r for r in rows if r["key"] == "photo.hero_left")["draft"]
    assert url.startswith("/media/")
    assert auth_client.get("/public/texts").json() == {}
    auth_client.post("/site/texts/publish")
    assert auth_client.get("/public/texts").json() == {"photo.hero_left": url}

    # words cannot be typed into a photo, a photo cannot go where words are, and junk is refused
    typed = auth_client.put("/site/texts/photo.hero_left", json={"value": "/media/x"})
    assert typed.status_code == 422
    assert (
        auth_client.post("/site/texts/home.intro/picture", files=png).status_code == 404
    )
    bad = {"file": ("a.png", b"not a picture", "image/png")}
    assert (
        auth_client.post("/site/texts/photo.hero_left/picture", files=bad).status_code
        == 400
    )

    auth_client.put("/site/texts/photo.hero_left", json={"value": None})
    auth_client.post("/site/texts/publish")
    assert auth_client.get("/public/texts").json() == {}
