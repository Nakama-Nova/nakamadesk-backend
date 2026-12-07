"""E-way bill: when a timber bill needs one, the figures to enter, and keeping the number."""

from decimal import Decimal

import pytest

from app.models.letter import BusinessProfile
from app.services import eway
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber_sale import bill, line, make_lot

KA, TN, MH = "29", "33", "27"


def D(v):
    return Decimal(str(v))


@pytest.fixture
def shop_gstin(db):
    """Give the business a GSTIN for one test, and put the profile back after."""
    row = db.get(BusinessProfile, 1)
    made = row is None
    if made:
        row = BusinessProfile(id=1, name="Vriksha Studios")
        db.add(row)
    before = row.gstin

    def set_to(state):
        row.gstin = f"{state}ABCDE1234F1Z5" if state else None
        db.commit()

    yield set_to
    if made:
        db.delete(row)
    else:
        row.gstin = before
    db.commit()


@pytest.mark.parametrize(
    "seller,buyer,limit",
    [(KA, KA, 50000), (TN, TN, 100000), (MH, MH, 100000), (MH, KA, 50000)],
)
def test_the_limit_depends_on_the_states(seller, buyer, limit):
    assert eway.limit_for(seller, buyer) == limit


def make_bill(c, db, rate):
    yard, lot = make_lot(c, db)
    r = bill(c, yard, [line(lot, 6, rate=rate)])  # 10 cft, plus 18 % GST
    assert r.status_code == 200, r.text
    return r.json()


def test_a_big_timber_bill_needs_one_and_lists_the_figures(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(KA)
    sale = make_bill(c, db, "5000")  # 59,000
    got = c.get(f"/sales/{sale['id']}/eway").json()
    assert got["needed"] and D(got["limit"]) == 50000 and not got["between_states"]
    assert got["from_state"] == KA and got["to_state"] == KA and got["warnings"] == []
    assert D(got["value"]) == 59000 and D(got["taxable"]) == 50000
    assert D(got["cgst"]) == 4500 and D(got["sgst"]) == 4500
    only = got["lines"][0]
    assert only["hsn"] == "4407" and D(only["taxable"]) == 50000
    assert D(only["quantity"]) == 10 and only["unit"] == "cft"


def test_a_small_bill_needs_none(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(KA)
    sale = make_bill(c, db, "1000")  # 11,800
    assert c.get(f"/sales/{sale['id']}/eway").json()["needed"] is False


def test_details_are_kept_and_another_state_is_warned_about(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(MH)
    sale = make_bill(c, db, "5000")  # 59,000: under Maharashtra's own limit
    assert c.get(f"/sales/{sale['id']}/eway").json()["needed"] is False
    r = c.put(
        f"/sales/{sale['id']}/eway",
        json={
            "to_state": KA,
            "vehicle_no": "ka 01 ab-1234",
            "distance_km": 320,
            "eway_bill_no": "1234 5678 9012",
        },
    )
    assert r.status_code == 200, r.text
    got = c.get(f"/sales/{sale['id']}/eway").json()
    assert got["needed"] and got["between_states"]
    assert got["vehicle_no"] == "KA01AB1234" and got["distance_km"] == 320
    assert got["eway_bill_no"] == "123456789012"
    assert any("IGST" in w for w in got["warnings"])


def test_without_our_gstin_it_says_so(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(None)
    sale = make_bill(c, db, "5000")
    got = c.get(f"/sales/{sale['id']}/eway").json()
    assert got["needed"] and any("GSTIN" in w for w in got["warnings"])


@pytest.mark.parametrize(
    "body",
    [
        {"vehicle_no": "x"},
        {"distance_km": 0},
        {"eway_bill_no": "123"},
        {"to_state": "99"},
    ],
)
def test_bad_details_are_refused(client_as, db, body):
    c, _ = client_as("owner")
    sale = make_bill(c, db, "1000")
    assert c.put(f"/sales/{sale['id']}/eway", json=body).status_code == 422


def test_a_missing_bill_is_404(client_as, db):
    c, _ = client_as("owner")
    gone = "00000000-0000-0000-0000-000000000000"
    assert c.get(f"/sales/{gone}/eway").status_code == 404
