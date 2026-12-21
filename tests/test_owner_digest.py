"""Unit tests for the daily WhatsApp owner digest."""

from unittest.mock import MagicMock, patch

from app.main import app
from app.services import owner_digest_service


def test_owner_digest_routes_registered():
    paths = list(app.openapi()["paths"].keys())
    assert any(p.endswith("/reports/owner-digest/preview") for p in paths)
    assert any(p.endswith("/reports/owner-digest/send") for p in paths)


def test_send_owner_digest_skips_without_phone(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(
        owner_digest_service, "build_owner_digest_text", lambda _db: "Summary"
    )
    monkeypatch.setattr(
        owner_digest_service.shop_settings,
        "values",
        lambda _db, _g: {"whatsapp": None},
    )
    res = owner_digest_service.send_owner_whatsapp_digest(db)
    assert res["sent"] is False
    assert "WhatsApp" in res["reason"]


def test_send_owner_digest_posts_when_configured(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(
        owner_digest_service, "build_owner_digest_text", lambda _db: "Daily Summary"
    )
    monkeypatch.setattr(
        owner_digest_service.shop_settings,
        "values",
        lambda _db, _g: {"whatsapp": "919876543210"},
    )
    monkeypatch.setattr(owner_digest_service.settings, "WHATSAPP_TOKEN", "tok")
    monkeypatch.setattr(owner_digest_service.settings, "WHATSAPP_PHONE_ID", "123")
    called = {}
    with patch.object(
        owner_digest_service.whatsapp_service,
        "_post_whatsapp",
        lambda to, body: called.update(to=to, body=body),
    ):
        res = owner_digest_service.send_owner_whatsapp_digest(db)
    assert res["sent"] is True
    assert called == {"to": "919876543210", "body": "Daily Summary"}
