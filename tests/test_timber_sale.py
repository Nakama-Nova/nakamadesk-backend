"""Timber on the counter bill: billed by cubic foot, running foot, piece or kg, with a
charge, taken off the lot, and put back exactly when the bill is cancelled."""

from decimal import Decimal

from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber import receive, setup_masters


def D(v):
    return Decimal(str(v))


def bill(c, place, lines, **extra):
    return c.post(
        "/sales/",
        json={
            "items": lines,
            "location_id": str(place.id),
            "payment_status": "paid",
            "payment_method": "cash",
            **extra,
        },
    )


def line(lot, pieces=1, **over):
    return {
        "timber_lot_id": lot["id"],
        "quantity": pieces,
        "unit": "cft",
        "rate": "1000",
        **over,
    }


def lot_now(c, lot):
    return next(
        x
        for x in c.get("/timber/lots", params={"limit": 200}).json()
        if x["id"] == lot["id"]
    )


def make_lot(c, db):
    yard = make_location(db, "Yard")
    sp, gr = setup_masters(c)
    lot = receive(
        c, sp, gr, yard
    ).json()  # 30 pieces, 10 ft x 12 x 2 in = 50 cft, 5/3 cft each
    return yard, lot


def test_a_cft_line_is_billed_by_volume_with_gst_and_leaves_the_lot(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    r = bill(c, yard, [line(lot, 6, rate="1000")])  # 6 pieces = 10 cft
    assert r.status_code == 200, r.text
    s = r.json()
    ln = s["items"][0]
    assert (
        D(ln["timber_qty"]) == 10
        and ln["timber_unit"] == "cft"
        and ln["item_id"] is None
    )
    assert (
        D(s["sub_total"]) == 10000
        and D(s["tax_total"]) == 1800
        and D(s["total_amount"]) == 11800
    )
    assert lot["lot_code"] in ln["item_name"]
    now = lot_now(c, lot)
    assert now["pieces"] == 24 and D(now["cft"]) == 40
    assert [m["kind"] for m in c.get(f"/timber/lots/{lot['id']}").json()["movements"]][
        -1
    ] == "sale"


def test_other_units_and_a_charge(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    rft = bill(
        c,
        yard,
        [
            line(
                lot,
                3,
                unit="rft",
                rate="40",
                charge="150",
                charge_note="cutting",
                gst_percent="12",
            )
        ],
    ).json()
    # 3 pieces x 10 ft = 30 running ft at 40 = 1200, + 150 cutting = 1350, 12% = 162
    assert D(rft["sub_total"]) == 1350 and D(rft["tax_total"]) == 162
    each = bill(c, yard, [line(lot, 2, unit="piece", rate="900")]).json()
    assert D(each["sub_total"]) == 1800 and D(each["items"][0]["timber_qty"]) == 2
    kg = bill(c, yard, [line(lot, 1, unit="kg", rate="35", timber_qty="42.5")]).json()
    assert D(kg["sub_total"]) == D("1487.50")
    assert lot_now(c, lot)["pieces"] == 24


def test_refusals_are_plain(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    other = make_location(db, "Shop2")
    assert "left" in bill(c, yard, [line(lot, 31)]).json()["detail"]
    assert "another place" in bill(c, other, [line(lot, 1)]).json()["detail"]
    assert (
        bill(
            c,
            yard,
            [{"timber_lot_id": lot["id"], "quantity": 1, "unit": "kg", "rate": "10"}],
        ).status_code
        == 422
    )  # weigh it
    assert (
        bill(c, yard, [{"timber_lot_id": lot["id"], "quantity": 1}]).status_code == 422
    )  # no unit or rate
    assert lot_now(c, lot)["pieces"] == 30  # nothing left the lot


def test_cancelling_the_bill_puts_the_exact_volume_back(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    s = bill(c, yard, [line(lot, 30)]).json()  # the whole lot: it is used up
    used = c.get(f"/timber/lots/{lot['id']}").json()
    assert used["status"] == "used_up"
    done = c.delete(f"/sales/{s['id']}", params={"reason": "wrong lot"})
    assert done.status_code == 200, done.text
    back = c.get(f"/timber/lots/{lot['id']}").json()
    assert (
        back["status"] == "in_stock" and back["pieces"] == 30 and D(back["cft"]) == 50
    )
    assert back["movements"][-1]["kind"] == "sale_return"


def test_timber_lines_cannot_be_returned_yet(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    s = bill(c, yard, [line(lot, 1)]).json()
    r = c.post(
        f"/sales/{s['id']}/returns",
        json={
            "items": [{"sale_item_id": s["items"][0]["id"], "quantity": 1}],
            "reason": "no",
            "refund_method": "cash",
        },
    )
    assert r.status_code == 422 and "cancel the bill" in r.json()["detail"]


def test_the_picker_lists_what_is_in_stock_at_that_place(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    rows = c.get("/sales/timber-lots", params={"place_id": str(yard.id)}).json()
    row = next(x for x in rows if x["id"] == lot["id"])
    assert (
        row["pieces"] == 30
        and D(row["cft_per_piece"]) == D("1.667")
        and lot["lot_code"] in row["label"]
    )
    assert (
        c.get(
            "/sales/timber-lots", params={"place_id": str(yard.id), "q": "zzzz"}
        ).json()
        == []
    )


def test_the_bill_pdf_and_invoice_view_work_with_a_timber_line(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    s = bill(c, yard, [line(lot, 3, charge="100", charge_note="cutting")]).json()
    pdf = c.get(f"/invoices/{s['invoice_number']}/pdf")
    assert pdf.status_code == 200, pdf.text
    listed = c.get("/invoices/", params={"limit": 100})
    assert listed.status_code == 200, listed.text
