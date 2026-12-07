"""The forest register of one yard: what came in, what was sawn, and what went out."""

from datetime import timedelta
from decimal import Decimal

from app.models.timber import _today
from app.services import timber_register
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber_sale import bill, line, make_lot


def D(v):
    return Decimal(str(v))


def log_lot(c, db, yard, sawn):
    """4 logs, 10 ft long with a 48 in girth, received with a permit."""
    r = c.post(
        "/timber/lots",
        json={
            "species_id": sawn["species_id"],
            "form": "log",
            "pieces": 4,
            "length_ft": "10",
            "girth_in": "48",
            "place_id": str(yard.id),
            "permit_no": "TP-77",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def read(db, yard, days_back=0):
    today = _today()
    return timber_register.build(db, yard.id, today - timedelta(days_back), today)


def test_a_day_in_the_yard(client_as, db):
    c, _ = client_as("owner")
    yard, planks = make_lot(c, db)  # 30 sawn pieces, 50 cft, bought in
    logs = log_lot(c, db, yard, planks)
    r = c.post(
        f"/timber/lots/{logs['id']}/convert",
        json={
            "pieces": 2,
            "outputs": [
                {"pieces": 6, "length_ft": "10", "width_in": "6", "thickness_in": "2"}
            ],
        },
    )
    assert r.status_code == 201, r.text
    made = r.json()["lots"][0]
    sale = bill(c, yard, [line(planks, 6)]).json()
    shed = make_location(db, "Shed")
    c.post(f"/timber/lots/{made['id']}/move", json={"place_id": str(shed.id)})

    reg = read(db, yard)
    got = {x["lot"] for x in reg["received"]}
    assert got == {planks["lot_code"], logs["lot_code"]}  # not what we sawed ourselves
    log_row = next(x for x in reg["received"] if x["lot"] == logs["lot_code"])
    assert log_row["permit"] == "TP-77" and log_row["pieces"] == 4

    (cut,) = reg["sawn"]
    assert cut["lot"] == logs["lot_code"] and cut["pieces"] == 2
    assert cut["cft"] == D(r.json()["taken_cft"])
    (out,) = reg["produced"]
    assert out["lot"] == made["lot_code"] and out["from_lot"] == logs["lot_code"]
    assert out["pieces"] == 6 and out["cft"] == D(made["cft"])

    sold, moved = reg["sent"]
    assert sold["lot"] == planks["lot_code"] and sold["pieces"] == 6
    assert sale["invoice_number"] in sold["details"] and sold["cft"] == 10
    # a moved lot carries what was in it, although the move itself changes no numbers
    assert moved["lot"] == made["lot_code"] and moved["pieces"] == 6
    assert shed.name in moved["details"]
    assert [x["lot"] for x in read(db, shed)["received"]] == [made["lot_code"]]


def test_returns_and_write_offs_are_other_changes(client_as, db):
    c, _ = client_as("owner")
    yard, planks = make_lot(c, db)
    sale = bill(c, yard, [line(planks, 6)]).json()
    c.post(
        f"/sales/{sale['id']}/returns",
        json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 2}],
            "reason": "wrong size",
            "refund_method": "cash",
        },
    )
    c.post(f"/timber/lots/{planks['id']}/write-off", json={"pieces": 1, "note": "rot"})
    assert [x["pieces"] for x in read(db, yard)["other"]] == [2, -1]


def test_the_period_holds(client_as, db):
    c, _ = client_as("owner")
    yard, _lot = make_lot(c, db)
    before = _today() - timedelta(10)
    reg = timber_register.build(db, yard.id, before, before)
    assert not any(reg.values())


def test_the_licence_number_and_the_printout(client_as, db):
    c, _ = client_as("owner")
    yard, _lot = make_lot(c, db)
    path = f"/timber/yards/{yard.id}/licence"
    assert c.get(path).json() == {"licence_no": None}
    r = c.put(path, json={"licence_no": "  SM/12/2026 "})
    assert r.json() == {"licence_no": "SM/12/2026"}
    today = _today().isoformat()
    ask = f"/timber/register.pdf?place_id={yard.id}&start_date={today}&end_date={today}"
    r = c.get(ask)
    assert r.status_code == 200 and r.content.startswith(b"%PDF"), r.text
    r = c.get(ask.replace(f"start_date={today}", "start_date=2099-01-01"))
    assert r.status_code == 422


def test_sales_staff_cannot_set_the_licence(client_as, db):
    c, _ = client_as("sales")
    yard = make_location(db, "Yard")
    r = c.put(f"/timber/yards/{yard.id}/licence", json={"licence_no": "X"})
    assert r.status_code == 403
