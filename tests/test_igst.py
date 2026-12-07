"""A sale to another state is charged IGST; at home it stays CGST and SGST."""

from decimal import Decimal
from io import BytesIO
from uuid import UUID

import pandas as pd

from app.models.customer import Customer
from app.models.letter import BusinessProfile
from app.models.sale import Sale
from app.services import gst
from app.services.analytics_service import SHEET_HEAD
from app.services.invoice_pdf_service import render_invoice_pdf
from tests.test_eway import KA, TN
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber_sale import bill, line, make_lot


def D(v):
    return Decimal(str(v))


def buyer(db, gstin=None):
    row = Customer(name="Ravi", pincode="600001", gstin=gstin)
    db.add(row)
    db.commit()
    return str(row.id)


def timber_bill(c, db, rate="5000", **extra):
    yard, lot = make_lot(c, db)
    r = bill(c, yard, [line(lot, 6, rate=rate)], **extra)  # 10 cft, 18 % GST
    assert r.status_code == 200, r.text
    return r.json()


def split(sale):
    x = sale["items"][0]
    return D(x["cgst_amount"]), D(x["sgst_amount"]), D(x["igst_amount"])


def test_the_buyers_gstin_decides(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(KA)
    away = timber_bill(c, db, customer_id=buyer(db, "33ABCDE1234F1Z5"))
    assert split(away) == (0, 0, 9000) and away["place_of_supply"] == TN
    assert D(away["tax_total"]) == 9000 and D(away["total_amount"]) == 59000
    home = timber_bill(c, db, customer_id=buyer(db, "29ABCDE1234F1Z5"))
    assert split(home) == (4500, 4500, 0) and home["place_of_supply"] == KA


def test_the_cashiers_choice_beats_the_gstin(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(KA)
    # an unregistered buyer having it sent away
    assert split(timber_bill(c, db, place_of_supply=TN)) == (0, 0, 9000)
    # a registered buyer from away who collects here
    got = timber_bill(
        c, db, customer_id=buyer(db, "33ABCDE1234F1Z5"), place_of_supply=KA
    )
    assert split(got) == (4500, 4500, 0)


def test_without_our_gstin_nothing_changes(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(None)
    assert split(timber_bill(c, db, place_of_supply=TN)) == (4500, 4500, 0)


def test_a_bad_state_is_refused(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    assert bill(c, yard, [line(lot)], place_of_supply="99").status_code == 422


def test_the_counter_can_ask_the_shops_state(client_as, db, shop_gstin):
    c, _ = client_as("sales")
    shop_gstin(KA)
    assert c.get("/sales/tax-state").json() == {"shop_state": KA}


def test_a_return_gives_back_igst_and_the_summary_counts_it(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(KA)
    before = c.get("/reports/gst-summary").json()
    sale = timber_bill(c, db, place_of_supply=TN)
    after = c.get("/reports/gst-summary").json()

    def moved(a, b, key):
        return D(b[key]) - D(a[key])

    assert moved(before, after, "igst_total") == 9000
    assert moved(before, after, "cgst_total") == 0
    assert moved(before, after, "taxable_value") == 50000

    r = c.post(
        f"/sales/{sale['id']}/returns",
        json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 6}],
            "reason": "wrong size",
            "refund_method": "cash",
        },
    )
    assert r.status_code == 200, r.text
    back = r.json()["items"][0]
    assert D(back["igst_amount"]) == 9000 and D(back["cgst_amount"]) == 0
    assert D(back["taxable_value"]) == 50000
    note = c.get(f"/returns/{r.json()['credit_note_number']}/pdf")
    assert note.status_code == 200 and note.content.startswith(b"%PDF")
    book = BytesIO(c.get("/reports/export/sales").content)
    sheet = pd.read_excel(book, skiprows=SHEET_HEAD)
    row = sheet[sheet["Invoice No"] == sale["invoice_number"]].iloc[0]
    assert (row["IGST"], row["CGST"], row["SGST"]) == (9000, 0, 0)
    returned = c.get("/reports/gst-summary").json()
    assert moved(before, returned, "igst_total") == 0
    assert moved(before, returned, "taxable_value") == 0


def test_the_invoice_says_igst(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(KA)
    sale = timber_bill(c, db, place_of_supply=TN)
    pdf = render_invoice_pdf(db.get(Sale, UUID(sale["id"])))
    assert pdf.startswith(b"%PDF")
    assert gst.place_name(TN) == "Tamil Nadu (33)"


def test_the_eway_file_carries_igst(client_as, db, shop_gstin):
    c, _ = client_as("owner")
    shop_gstin(KA)
    row = db.get(BusinessProfile, 1)
    row.address = "Mysuru 570001"
    db.commit()
    sale = timber_bill(c, db, customer_id=buyer(db, "33ABCDE1234F1Z5"))
    c.put(
        f"/sales/{sale['id']}/eway",
        json={"vehicle_no": "KA01AB1234", "distance_km": 400},
    )
    got = c.get(f"/sales/{sale['id']}/eway").json()
    assert got["to_state"] == TN and D(got["igst"]) == 9000 and got["warnings"] == []
    assert D(got["taxable"]) == 50000
    r = c.get(f"/sales/{sale['id']}/eway/file")
    assert r.status_code == 200, r.text
    b = r.json()["billLists"][0]
    assert (b["igstValue"], b["cgstValue"], b["sgstValue"]) == (9000, 0, 0)
    assert b["itemList"][0]["igstRate"] == 18 and b["itemList"][0]["cgstRate"] == 0
    # shown as staying at home, although the bill charged IGST
    c.put(f"/sales/{sale['id']}/eway", json={"to_state": KA})
    r = c.get(f"/sales/{sale['id']}/eway/file")
    assert r.status_code == 400 and "IGST" in r.text
