"""Tests for finance machine depreciation preview & posting."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.finance import service as finance_service
from app.main import app
from app.models.machine import Machine
from tests.test_iam import make_user


def test_depreciation_routes_registered():
    paths = list(app.openapi()["paths"].keys())
    assert any(p.endswith("/finance/depreciation/preview") for p in paths)
    assert any(p.endswith("/finance/depreciation/run") for p in paths)


def test_preview_and_run_depreciation_is_idempotent(db):
    owner = make_user(db, "owner")
    m = Machine(
        tag=f"CNC-{uuid4().hex[:6]}",
        name="CNC Router",
        status="active",
        purchase_date=date(2025, 1, 1),
        purchase_cost=Decimal("120000.00"),
        useful_life_years=5,
        salvage_value=Decimal("0.00"),
    )
    db.add(m)
    db.commit()

    as_of = date(2026, 1, 1)
    prev = finance_service.preview_depreciation(db, as_of)
    assert Decimal(prev["to_post"]) >= Decimal("24000.00")

    res1 = finance_service.run_depreciation(db, owner.id, as_of)
    assert res1["posted"] is True
    assert Decimal(res1["amount"]) >= Decimal("24000.00")

    # Running again for the same date posts nothing new
    res2 = finance_service.run_depreciation(db, owner.id, as_of)
    assert res2["posted"] is False
    assert res2["amount"] == "0.00"
