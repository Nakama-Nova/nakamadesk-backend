"""Unit tests for owner-configurable WhatsApp bot settings and 2-way webhook."""

import hashlib
import hmac
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.main import app
from app.models.whatsapp_bot import WhatsAppGateway, WhatsAppSession
from app.services import whatsapp_bot_service


def test_whatsapp_bot_routes_registered():
    paths = list(app.openapi()["paths"].keys())
    assert any(p.endswith("/whatsapp-bot/settings") for p in paths)
    assert any(p.endswith("/public/whatsapp/webhook") for p in paths)


def test_save_and_get_settings_encrypts_secrets(monkeypatch):
    monkeypatch.setattr(whatsapp_bot_service.settings, "WHATSAPP_TOKEN", "")
    monkeypatch.setattr(whatsapp_bot_service.settings, "WHATSAPP_PHONE_ID", "")
    db = MagicMock()
    db.get.return_value = None

    with pytest.raises(HTTPException) as exc:
        whatsapp_bot_service.save_settings(db, {"enabled": True})
    assert exc.value.status_code == 422

    row = WhatsAppGateway(id=1, enabled=False)
    db.get.return_value = row
    view = whatsapp_bot_service.save_settings(
        db,
        {
            "phone_number_id": "1234567890",
            "verify_token": "vriksha-verify",
            "access_token": "EAAG-secret-token",
            "app_secret": "app-sec-123",
            "enabled": True,
        },
    )
    assert view["enabled"] is True
    assert view["phone_number_id"] == "1234567890"
    assert view["verify_token"] == "vriksha-verify"
    assert view["has_access_token"] is True
    assert view["has_app_secret"] is True
    assert "EAAG-secret-token" not in str(view)
    assert "app-sec-123" not in str(view)
    assert row.access_token_enc != "EAAG-secret-token"


def test_verify_webhook_and_signature():
    db = MagicMock()
    row = WhatsAppGateway(
        id=1,
        enabled=True,
        verify_token="my-verify-tok",
        app_secret_enc=whatsapp_bot_service._seal("super-secret"),
    )
    db.get.return_value = row

    assert (
        whatsapp_bot_service.verify_webhook(db, "subscribe", "my-verify-tok", "999")
        == "999"
    )
    with pytest.raises(HTTPException) as exc:
        whatsapp_bot_service.verify_webhook(db, "subscribe", "wrong", "999")
    assert exc.value.status_code == 403

    body = b'{"entry":[]}'
    sig = "sha256=" + hmac.new(b"super-secret", body, hashlib.sha256).hexdigest()
    whatsapp_bot_service.verify_signature(db, body, sig)
    with pytest.raises(HTTPException) as exc2:
        whatsapp_bot_service.verify_signature(db, body, "sha256=bad")
    assert exc2.value.status_code == 403


def test_handle_webhook_sends_interactive_menu_on_hi(monkeypatch):
    db = MagicMock()
    sess = WhatsAppSession(phone="919876543210", state="MENU", context_json="{}")
    db.get.side_effect = lambda model, key: (
        WhatsAppGateway(
            id=1,
            enabled=True,
            phone_number_id="12345",
            access_token_enc=whatsapp_bot_service._seal("tok"),
        )
        if model is WhatsAppGateway
        else sess
    )
    sent = []
    with patch.object(
        whatsapp_bot_service,
        "_send_payload",
        lambda tok, pid, payload: sent.append((tok, pid, payload)),
    ):
        res = whatsapp_bot_service.handle_webhook(
            db,
            {
                "entry": [
                    {
                        "changes": [
                            {
                                "value": {
                                    "contacts": [
                                        {
                                            "wa_id": "919876543210",
                                            "profile": {"name": "Ravi"},
                                        }
                                    ],
                                    "messages": [
                                        {
                                            "from": "9876543210",
                                            "type": "text",
                                            "text": {"body": "Hi"},
                                        }
                                    ],
                                }
                            }
                        ]
                    }
                ]
            },
        )
    assert res == {"ok": True, "handled": 1}
    assert len(sent) == 1
    assert sent[0][2]["type"] == "interactive"
    assert sent[0][2]["interactive"]["type"] == "list"
