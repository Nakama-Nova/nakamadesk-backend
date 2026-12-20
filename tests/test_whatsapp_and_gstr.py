"""Tests for WhatsApp order notifications and GSTR-1 / GSTR-3B exports."""

from datetime import date

from app.core.config import settings
from app.models.customer import Customer
from app.models.order import Order
from app.services import whatsapp_service
from tests.test_iam import act_as, make_user, seeded  # noqa: F401


def test_whatsapp_phone_normalization_and_messages(db, monkeypatch):
    assert whatsapp_service.normalize_phone("9876543210") == "919876543210"
    assert whatsapp_service.normalize_phone("+91 98765 43210") == "919876543210"
    assert whatsapp_service.normalize_phone("12345") is None

    c = Customer(name="Lakshmi", phone="9876543210")
    db.add(c)
    db.flush()
    order = Order(
        order_number="ORD-2026-9001",
        customer_id=c.id,
        order_type="custom",
        status="confirmed",
        estimated_amount=15000,
        advance_paid=5000,
    )
    db.add(order)
    db.commit()

    sent = []
    monkeypatch.setattr(settings, "WHATSAPP_TOKEN", "tok")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_ID", "12345")
    monkeypatch.setattr(
        whatsapp_service, "_post_whatsapp", lambda to, body: sent.append((to, body))
    )

    whatsapp_service._send(db, order.id, "order_confirmed")
    whatsapp_service._send(db, order.id, "order_ready")
    assert len(sent) == 2
    assert sent[0][0] == "919876543210"
    assert "ORD-2026-9001" in sent[0][1]
    assert "ready for dispatch" in sent[1][1]


def test_gstr1_and_gstr3b_endpoints(client, db):
    act_as(make_user(db, "owner"))
    today = date.today().isoformat()

    r1 = client.get("/reports/gstr1", params={"start_date": today, "end_date": today})
    assert r1.status_code == 200
    body1 = r1.json()
    assert set(body1.keys()) == {"b2b", "b2c", "hsn"}

    r1_csv = client.get(
        "/reports/gstr1",
        params={"start_date": today, "end_date": today, "format": "csv"},
    )
    assert r1_csv.status_code == 200
    assert "GSTR-1 B2B Invoices" in r1_csv.text

    r3 = client.get("/reports/gstr3b", params={"start_date": today, "end_date": today})
    assert r3.status_code == 200
    assert "outward_taxable_supplies" in r3.json()

    r3_csv = client.get(
        "/reports/gstr3b",
        params={"start_date": today, "end_date": today, "format": "csv"},
    )
    assert r3_csv.status_code == 200
    assert "GSTR-3B Table 3.1" in r3_csv.text
