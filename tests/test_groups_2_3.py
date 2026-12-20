"""Unit tests for Group 2 & Group 3 features."""

from types import SimpleNamespace
from unittest.mock import patch

from app.main import app
from app.services import order_progress_service, shop_settings, whatsapp_service
from app.services.care_certificate_service import generate_care_certificate_pdf


def test_care_certificate_pdf_generates_valid_pdf():
    order = SimpleNamespace(
        order_number="ORD-2026-0001",
        customer_name="Ramesh Sharma",
        custom_specs={"wood_type": "Burma Teak"},
        items=[SimpleNamespace(item_name="Carved Door", quantity=2)],
    )
    pdf = generate_care_certificate_pdf(order)
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 500


def test_dispatch_crating_stage_present():
    assert "dispatch_crating" in order_progress_service.STAGES


def test_whatsapp_template_payload(monkeypatch):
    monkeypatch.setattr(whatsapp_service.settings, "WHATSAPP_TOKEN", "tok")
    monkeypatch.setattr(whatsapp_service.settings, "WHATSAPP_PHONE_ID", "123")
    monkeypatch.setattr(whatsapp_service.settings, "WHATSAPP_TEMPLATE_LANG", "en")

    captured = {}

    class FakeResp:
        status_code = 200
        text = "{}"

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, headers=None):
            captured["json"] = json
            return FakeResp()

    with patch.object(whatsapp_service.httpx, "Client", FakeClient):
        whatsapp_service._post_whatsapp(
            "919876543210",
            "fallback",
            template_name="order_confirmed_tpl",
            template_params=["ORD-2026-0001"],
        )

    assert captured["json"]["type"] == "template"
    assert captured["json"]["template"]["name"] == "order_confirmed_tpl"
    assert (
        captured["json"]["template"]["components"][0]["parameters"][0]["text"]
        == "ORD-2026-0001"
    )


def test_shop_settings_alerts_includes_whatsapp():
    defaults = shop_settings.built_in("alerts")
    assert "whatsapp_notifications_enabled" in defaults
    assert "whatsapp_use_templates" in defaults


def test_new_routes_registered():
    paths = list(app.openapi()["paths"].keys())
    for suffix in (
        "/estimates/{estimate_id}/convert",
        "/production/jobs/{job_id}/machine-logs",
        "/orders/{order_id}/care-certificate",
        "/reports/partners",
        "/stock-locations/transfers/{transfer_id}/receive",
        "/account/link-guest-orders",
    ):
        assert any(p.endswith(suffix) for p in paths), f"Missing route {suffix}"
