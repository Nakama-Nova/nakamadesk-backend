"""Settings the owner fills in forms: saving, checking, who may, and that the app obeys them."""

import uuid

import pytest

from app.core.config import settings
from app.models.audit_log import AuditLog
from app.models.letter import Letter
from app.models.shop_setting import ShopSetting
from app.services import public_service
from tests.test_iam import act_as, make_user


@pytest.fixture(autouse=True)
def clean(db):
    """The test database keeps rows between tests."""
    db.query(ShopSetting).delete()
    db.commit()
    yield
    db.query(ShopSetting).delete()
    db.commit()


def put(client, group, **values):
    return client.put(f"/settings/{group}", json=values)


def test_unsaved_settings_are_the_built_in_values(client, db, monkeypatch):
    monkeypatch.setattr(settings, "DELIVERY_PINCODES", ["575001"])
    act_as(make_user(db, "owner"))
    groups = client.get("/settings").json()
    assert groups["policy"]["values"] == {
        "report_within_hours": 48,
        "refund_within_days": 7,
        "privacy_reply_days": 30,
    }
    assert groups["website"]["values"]["delivery_pincodes"] == ["575001"]
    assert groups["payments"]["values"]["min_online_payment"] == 100
    assert groups["quotation"]["values"]["valid_days"] == 15
    assert groups["policy"]["saved"] == {}


def test_only_what_is_sent_changes_and_null_goes_back_to_the_built_in(client, db):
    act_as(make_user(db, "owner"))
    assert put(client, "policy", report_within_hours=72).status_code == 200
    r = put(client, "policy", refund_within_days=10)
    assert r.json()["values"]["report_within_hours"] == 72
    assert r.json()["values"]["refund_within_days"] == 10
    r = put(client, "policy", report_within_hours=None)
    assert r.json()["values"]["report_within_hours"] == 48
    assert r.json()["saved"] == {"refund_within_days": 10}


@pytest.mark.parametrize(
    "group,values",
    [
        ("policy", {"report_within_hours": 0}),
        ("policy", {"refund_within_days": "soon"}),
        ("policy", {"no_such_setting": 1}),
        ("website", {"delivery_pincodes": ["5"]}),
        ("website", {"trust_points": [{"title": "Only one", "text": "x"}]}),
        ("payments", {"upi_id": "not a upi id"}),
        ("payments", {"min_online_payment": 0}),
        ("shop", {"whatsapp": "12"}),
        ("alerts", {"alert_email": "nobody"}),
        ("alerts", {"eway_state_limits": {"99": 100000}}),
    ],
)
def test_a_wrong_value_is_refused_and_nothing_is_saved(client, db, group, values):
    act_as(make_user(db, "owner"))
    assert put(client, group, **values).status_code == 422
    assert db.query(ShopSetting).count() == 0


def test_no_such_group(client, db):
    act_as(make_user(db, "owner"))
    assert put(client, "secrets", a=1).status_code == 404


@pytest.mark.parametrize(
    "group,values,roles",
    [
        ("shop", {"whatsapp": "+91 98765 43210"}, {"owner"}),
        ("website", {"announcement_default": "Hello"}, {"owner", "manager"}),
        ("policy", {"refund_within_days": 9}, {"owner"}),
        ("payments", {"upi_name": "Shop"}, {"owner"}),
        ("quotation", {"valid_days": 20}, {"owner", "manager"}),
        ("hr_letters", {"probation_months": 6}, {"owner"}),
        ("alerts", {"budget_warn_percent": 90}, {"owner"}),
    ],
)
def test_who_may_change_each_group(client, db, group, values, roles):
    for role in ("owner", "manager", "sales", "accountant", "worker"):
        act_as(make_user(db, role))
        status = put(client, group, **values).status_code
        assert status == (200 if role in roles else 403), role


def test_staff_read_what_the_apps_need_but_not_the_owners_own(client, db):
    act_as(make_user(db, "sales"))
    groups = client.get("/settings").json()
    assert {"shop", "website", "policy", "payments", "quotation"} <= set(groups)
    assert "alerts" not in groups and "hr_letters" not in groups
    assert not groups["payments"]["can_edit"]


def test_a_save_is_written_to_the_audit_trail(client, db):
    owner = make_user(db, "owner")
    act_as(owner)
    put(client, "policy", refund_within_days=10)
    row = (
        db.query(AuditLog)
        .filter(AuditLog.table_name == "shop_settings", AuditLog.user_id == owner.id)
        .one()
    )
    assert row.row_id == "policy" and row.new_data == {"refund_within_days": 10}


def test_the_website_gets_the_saved_values_and_no_private_ones(client, db):
    act_as(make_user(db, "owner"))
    put(client, "shop", whatsapp="+91 98765 43210")
    put(client, "policy", report_within_hours=72)
    put(client, "payments", upi_id="shop@okbank", pay_phone="+91 90000 00000")
    put(client, "website", announcement_default="Festival hours")
    put(client, "alerts", alert_email="me@example.com")
    body = client.get("/public/settings").json()
    assert body["whatsapp"] == "919876543210"
    assert body["report_within_hours"] == 72
    assert body["upi_id"] == "shop@okbank"
    assert body["announcement_default"] == "Festival hours"
    assert body["trust_points"] is None  # the website keeps its own lines
    assert body["name"] and body["gst_registered"] in (True, False)
    assert body["policy_updated"]
    assert "me@example.com" not in str(body)


def test_delivery_pincodes_from_the_form_are_obeyed(client, db, monkeypatch):
    monkeypatch.setattr(settings, "DELIVERY_PINCODES", ["575001"])
    act_as(make_user(db, "manager"))
    put(client, "website", delivery_pincodes=["574201", " 574202 "])

    def check(pincode):
        return client.get("/public/delivery-check", params={"pincode": pincode}).json()

    assert check("574201")["serviceable"] and check("574202")["serviceable"]
    assert not check("575001")["serviceable"]
    put(client, "website", delivery_pincodes=[])  # empty: deliver anywhere
    assert check("600001")["serviceable"]


def test_payment_details_from_the_form_are_obeyed(client, db, monkeypatch):
    monkeypatch.setattr(settings, "PAY_UPI_ID", "old@okbank")
    assert client.get("/public/payment-info").json()["upi_id"] == "old@okbank"
    act_as(make_user(db, "owner"))
    put(client, "payments", upi_id="new@okbank", pay_phone="+91 90000 11111")
    info = client.get("/public/payment-info").json()
    assert info["upi_id"] == "new@okbank" and info["phone"] == "+91 90000 11111"
    assert "new@okbank" in public_service.upi_link(db, f"ORD-{uuid.uuid4().hex[:6]}")


def test_eway_limits_and_budget_warning_follow_the_form(client, db):
    from app.services import eway

    assert eway.limit_for(db, "27", "27") == 100000
    act_as(make_user(db, "owner"))
    put(client, "alerts", eway_state_limits={"29": 75000}, eway_between_states=60000)
    db.expire_all()
    assert eway.limit_for(db, "29", "29") == 75000
    assert eway.limit_for(db, "27", "27") == 60000  # no own limit saved any more
    assert eway.limit_for(db, "29", "27") == 60000


def test_a_quotation_takes_the_saved_days_and_terms(client, db):
    act_as(make_user(db, "owner"))
    put(client, "quotation", valid_days=30, terms=["Half now."])
    r = client.post(
        "/letters/quotation",
        json={
            "party_name": "Asha",
            "issued_on": "2026-12-01",
            "lines": [{"description": "Stool", "unit_price": "100"}],
        },
    )
    assert r.status_code == 201, r.text
    printed = db.get(Letter, uuid.UUID(r.json()["id"])).payload
    assert printed["valid_until"] == "2026-12-31"
    assert printed["terms"] == ["Half now."]


def test_emails_carry_the_name_on_the_letterhead(client, db):
    from app.services import brand

    act_as(make_user(db, "owner"))
    client.put("/letters/profile", json={"name": "Teak House"})
    try:
        assert brand.shop_name() == "Teak House"
    finally:
        client.put("/letters/profile", json={"name": "Vriksha Studios"})


def test_the_start_of_a_pincode_covers_a_whole_area(client, db):
    act_as(make_user(db, "owner"))
    put(client, "website", delivery_pincodes=["560", "51", "500033"])

    def served(pincode):
        r = client.get("/public/delivery-check", params={"pincode": pincode})
        return r.json()["serviceable"]

    assert served("560001") and served("517501") and served("500033")
    assert not served("570001") and not served("500034")
