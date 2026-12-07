"""E-way bill: when a timber bill needs one, the figures to enter, and keeping the number."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

import pytest

from app.models.customer import Customer
from app.models.letter import BusinessProfile
from app.models.sale import Sale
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


def ready_to_upload(c, db, shop_gstin):
    """A 59,000 timber bill with everything the government file asks for."""
    shop_gstin(KA)
    row = db.get(BusinessProfile, 1)
    row.address = "12, Timber Yard Road, Mysuru - 570001"
    db.commit()
    sale = make_bill(c, db, "5000")
    saved = db.get(Sale, UUID(sale["id"]))
    saved.customer = Customer(name="Ravi", address="4 'MG' Road", pincode="560001")
    saved.invoice_date = datetime(2026, 12, 6, 20, 0)  # 01:30 on the 7th in India
    db.commit()
    c.put(
        f"/sales/{sale['id']}/eway",
        json={"vehicle_no": "KA01AB1234", "distance_km": 40},
    )
    return sale


def test_the_upload_file_follows_the_portals_layout(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    sale = ready_to_upload(c, db, shop_gstin)
    r = c.get(f"/sales/{sale['id']}/eway/file")
    assert r.status_code == 200, r.text
    assert ".json" in r.headers["content-disposition"]
    got = r.json()
    assert got["version"] and len(got["billLists"]) == 1
    b = got["billLists"][0]
    assert (
        b["userGstin"] == b["fromGstin"] == "29ABCDE1234F1Z5" and b["toGstin"] == "URP"
    )
    assert (b["supplyType"], b["subSupplyType"], b["docType"], b["transType"]) == (
        "O",
        1,
        "INV",
        1,
    )
    assert b["docNo"] == sale["invoice_number"] and b["docDate"] == "07/12/2026"
    assert b["fromPincode"] == 570001 and b["toPincode"] == 560001
    assert b["fromStateCode"] == b["actualFromStateCode"] == 29
    assert b["toStateCode"] == b["actualToStateCode"] == 29
    assert (b["totalValue"], b["cgstValue"], b["sgstValue"], b["igstValue"]) == (
        50000,
        4500,
        4500,
        0,
    )
    assert b["totInvValue"] == 59000 and b["OthValue"] == 0
    assert (b["transMode"], b["transDistance"], b["vehicleNo"], b["vehicleType"]) == (
        1,
        40,
        "KA01AB1234",
        "R",
    )
    assert b["toAddr1"] == "4 MG Road" and b["mainHsnCode"] == "4407"
    item = b["itemList"][0]
    # the portal has no cubic foot: 10 cft goes as cubic metres, and the text keeps cft
    assert item["qtyUnit"] == "CBM" and item["quantity"] == 0.283
    assert "10 cft" in item["productDesc"]
    assert (item["cgstRate"], item["sgstRate"], item["igstRate"]) == (9, 9, 0)
    assert item["taxableAmount"] == 50000 and item["hsnCode"] == "4407"


def test_the_upload_file_names_everything_missing(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(KA)
    sale = make_bill(c, db, "5000")
    r = c.get(f"/sales/{sale['id']}/eway/file")
    assert r.status_code == 400
    for word in (
        "your business address",
        "customer's 6-digit PIN",
        "vehicle",
        "distance",
    ):
        assert word in r.text, word


def test_no_upload_file_for_another_state_until_bills_charge_igst(
    client_as, db, shop_gstin
):
    c, _ = client_as("owner")
    sale = ready_to_upload(c, db, shop_gstin)
    c.put(f"/sales/{sale['id']}/eway", json={"to_state": TN})
    r = c.get(f"/sales/{sale['id']}/eway/file")
    assert r.status_code == 400 and "IGST" in r.text
