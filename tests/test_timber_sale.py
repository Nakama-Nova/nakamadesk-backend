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


def give_back(c, sale, pieces=1, restock=True, offcut=None):
    item = {"sale_item_id": sale["items"][0]["id"], "quantity": pieces}
    if offcut:
        item["offcut"] = offcut
    return c.post(
        f"/sales/{sale['id']}/returns",
        json={
            "items": [item],
            "reason": "brought back",
            "refund_method": "cash",
            "restock": restock,
        },
    )


def detail(c, lot_id):
    return c.get(f"/timber/lots/{lot_id}").json()


def test_returned_pieces_go_back_to_their_lot_and_the_money_comes_back(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    s = bill(c, yard, [line(lot, 30)]).json()  # all 30: 50 cft, the lot is used up
    first = give_back(c, s, 7)
    assert first.status_code == 200, first.text
    assert D(first.json()["refund_amount"]) == D("13766.67")  # 59,000 x 7/30
    note = first.json()["credit_note_number"]
    pdf = c.get(f"/returns/{note}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF", pdf.text
    mid = detail(c, lot["id"])
    assert mid["status"] == "in_stock" and mid["pieces"] == 7
    assert give_back(c, s, 23).status_code == 200
    back = detail(c, lot["id"])
    assert back["pieces"] == 30 and D(back["cft"]) == 50  # part returns add up exactly
    assert give_back(c, s, 1).status_code == 422  # nothing left to return


def test_damaged_timber_is_refunded_but_not_restocked(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    s = bill(c, yard, [line(lot, 3)]).json()
    assert give_back(c, s, 3, restock=False).status_code == 200
    assert detail(c, lot["id"])["pieces"] == 27


def test_a_cut_sale_keeps_the_offcut_as_its_own_lot(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)  # 10 ft x 12 x 2 in
    r = bill(c, yard, [line(lot, 1, timber_qty="1.0", offcut={"length_ft": "4"})])
    assert r.status_code == 200, r.text
    cut = detail(c, r.json()["items"][0]["timber_offcut_lot_id"])
    assert cut["pieces"] == 1 and D(cut["length_ft"]) == 4 and D(cut["width_in"]) == 12
    assert D(cut["cft"]) == D("0.667") and cut["place_id"] == str(yard.id)
    assert lot["lot_code"] in cut["notes"] and lot_now(c, lot)["pieces"] == 29


def test_an_offcut_cannot_hold_more_wood_than_left_the_lot(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    r = bill(c, yard, [line(lot, 1, offcut={"length_ft": "11"})])
    assert r.status_code == 422 and "cannot be more" in r.json()["detail"]
    assert lot_now(c, lot)["pieces"] == 30


def test_cut_timber_comes_back_only_as_what_is_measured(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    s = bill(c, yard, [line(lot, 1, offcut={"length_ft": "4"})]).json()
    r = give_back(c, s)
    assert r.status_code == 422 and "measure what came back" in r.json()["detail"]
    assert give_back(c, s, offcut={"length_ft": "6"}).status_code == 200
    assert lot_now(c, lot)["pieces"] == 29
    sizes = [
        D(x["length_ft"])
        for x in c.get("/timber/lots", params={"limit": 200}).json()
        if x["place_id"] == str(yard.id)
    ]
    assert sorted(sizes) == [4, 6, 10]


def test_deleting_a_cut_bill_removes_its_offcut_unless_it_was_used(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    s = bill(c, yard, [line(lot, 1, offcut={"length_ft": "4"})]).json()
    cut_id = s["items"][0]["timber_offcut_lot_id"]
    assert (
        c.delete(f"/sales/{s['id']}", params={"reason": "wrong size"}).status_code
        == 200
    )
    assert detail(c, cut_id)["status"] == "written_off"
    assert lot_now(c, lot)["pieces"] == 30
    s2 = bill(c, yard, [line(lot, 1, offcut={"length_ft": "4"})]).json()
    cut2 = s2["items"][0]["timber_offcut_lot_id"]
    assert bill(c, yard, [line({"id": cut2}, 1)]).status_code == 200
    r = c.delete(f"/sales/{s2['id']}", params={"reason": "too late"})
    assert r.status_code == 409 and "offcut" in r.json()["detail"]


def test_a_bill_with_a_timber_return_cannot_be_deleted(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    s = bill(c, yard, [line(lot, 2)]).json()
    assert give_back(c, s, 1).status_code == 200
    r = c.delete(f"/sales/{s['id']}", params={"reason": "all wrong"})
    assert r.status_code == 409 and "return the rest" in r.json()["detail"]
    assert lot_now(c, lot)["pieces"] == 29
