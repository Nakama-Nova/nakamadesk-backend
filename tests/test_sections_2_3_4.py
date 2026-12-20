"""Tests for timber yield summary, ageing report, care reminders, and sync version."""

from datetime import datetime, timedelta, timezone

from app.models.customer import Customer
from app.models.order import Order
from app.schemas.sync import SyncPullResponse, SyncPushResponse
from tests.test_iam import act_as, make_user, seeded  # noqa: F401


def test_sync_protocol_version_present():
    push = SyncPushResponse(success=[], failed=[])
    pull = SyncPullResponse(items=[], sales=[], attendance=[], raw_materials=[])
    assert push.sync_protocol_version == 1
    assert pull.sync_protocol_version == 1


def test_timber_yield_ageing_and_care_reminders(client, db):
    act_as(make_user(db, "owner"))

    c = Customer(name="Meena", phone="9876543210")
    db.add(c)
    db.flush()

    now = datetime.now(timezone.utc)
    # Unpaid order 45 days old -> 31_60 bucket
    db.add(
        Order(
            order_number="ORD-2026-8801",
            customer_id=c.id,
            order_type="custom",
            status="confirmed",
            estimated_amount=20000,
            advance_paid=5000,
            order_date=now - timedelta(days=45),
        )
    )
    # Delivered order 180 days ago -> 6_months care reminder
    db.add(
        Order(
            order_number="ORD-2026-8802",
            customer_id=c.id,
            order_type="custom",
            status="delivered",
            final_amount=10000,
            advance_paid=10000,
            order_date=now - timedelta(days=200),
            delivered_at=now - timedelta(days=180),
        )
    )
    db.commit()

    y = client.get("/timber/yield-summary")
    assert y.status_code == 200
    assert "overall_yield_percent" in y.json()

    age = client.get("/reports/ageing")
    assert age.status_code == 200
    data = age.json()
    assert data["customers"]["buckets"]["31_60"] >= 15000.0
    assert any(r["reference"] == "ORD-2026-8801" for r in data["customers"]["rows"])

    care = client.get("/reports/care-reminders")
    assert care.status_code == 200
    reminders = care.json()
    assert any(
        r["order_number"] == "ORD-2026-8802" and r["milestone"] == "6_months"
        for r in reminders
    )
