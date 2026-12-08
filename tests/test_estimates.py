"""Estimates: working out a price, quoting it, and turning it into the order or building."""

from decimal import Decimal

from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber import setup_masters
from tests.test_timber_prices import rate

D = Decimal


def line(rate_, quantity=1, section="other", description="Work", **over):
    return {
        "section": section,
        "description": description,
        "quantity": str(quantity),
        "unit": "pc",
        "rate": str(rate_),
        **over,
    }


def body(kind="furniture", **over):
    return {
        "kind": kind,
        "title": "Teak cot",
        "party_name": "Ravi",
        "party_phone": "9000000001",
        "lines": [
            line(2500, 8, "wood", "Teak"),
            line(900, 10, "labour", "Carpenter days"),
        ],
        "profit_percent": "25",
        **over,
    }


def make(c, **over):
    r = c.post("/estimates", json=body(**over))
    assert r.status_code == 201, r.text
    return r.json()


def accept(c, e, **over):
    return c.post(f"/estimates/{e['id']}/accept", json=over)


def test_a_furniture_price_is_cost_plus_profit_with_gst_on_top(client_as):
    c, _ = client_as("manager")
    e = make(c, gst_percent="18")
    assert e["number"].startswith("EST-")
    assert D(e["cost"]) == 29000
    assert D(e["price"]) == 36250
    assert D(e["gst_amount"]) == 6525
    assert D(e["total"]) == 42775
    assert D(e["expected_profit"]) == 7250


def test_a_typed_price_replaces_the_worked_out_one(client_as):
    c, _ = client_as("manager")
    e = make(c, quoted_amount="35000")
    assert D(e["total"]) == 35000
    assert D(e["expected_profit"]) == 6000


def test_a_timber_line_takes_the_rate_from_the_price_list_and_keeps_it(client_as):
    c, _ = client_as("manager")
    sp, gr = setup_masters(c)
    rate(c, sp, "3000")
    wood = {
        "section": "wood",
        "quantity": "12.5",
        "unit": "cft",
        "species_id": sp["id"],
        "grade_id": gr["id"],
        "form": "sawn",
    }
    e = make(c, kind="timber", lines=[wood], profit_percent="0")
    assert D(e["total"]) == 37500
    assert sp["name"] in e["lines"][0]["description"]
    rate(c, sp, "4000")
    assert D(c.get(f"/estimates/{e['id']}").json()["total"]) == 37500
    no_rate = {**wood, "unit": "kg"}
    r = c.post("/estimates", json=body(kind="timber", lines=[no_rate]))
    assert r.status_code == 422


def test_demolition_says_what_we_can_pay_or_what_they_should_pay(client_as):
    c, _ = client_as("manager")
    rich = [line(500000, section="recovered"), line(100000, section="labour")]
    e = make(c, kind="demolition", lines=rich, gst_percent="18")
    assert e["direction"] == "we_pay"
    assert D(e["price"]) == 300000  # 500000 / 1.25 - 100000
    assert D(e["gst_amount"]) == 0
    assert D(e["expected_profit"]) == 100000

    poor = [line(20000, section="recovered"), line(100000, section="labour")]
    e = make(c, kind="demolition", lines=poor)
    assert e["direction"] == "they_pay"
    assert D(e["total"]) == 105000  # 100000 * 1.25 - 20000


def test_bad_lines_are_refused(client_as):
    c, _ = client_as("manager")
    for bad in (
        body(lines=[]),
        body(lines=[line(5, section="recovered")]),
        body(lines=[line(5, description=None)]),
        body(party_name=None),
        body(lines=[line(99999999, 9999999)]),
    ):
        assert c.post("/estimates", json=bad).status_code == 422


def test_only_the_owner_and_manager_see_costs(client_as):
    c, _ = client_as("manager")
    e = make(c)
    sales, _ = client_as("sales")
    assert sales.get("/estimates").status_code == 403
    assert sales.get(f"/estimates/{e['id']}").status_code == 403
    assert sales.post("/estimates", json=body()).status_code == 403


def test_an_open_estimate_can_be_edited_and_a_rejected_one_cannot(client_as):
    c, _ = client_as("manager")
    e = make(c)
    r = c.put(f"/estimates/{e['id']}", json=body(profit_percent="0"))
    assert r.status_code == 200 and D(r.json()["total"]) == 29000
    assert c.post(f"/estimates/{e['id']}/reject").json()["status"] == "rejected"
    assert c.put(f"/estimates/{e['id']}", json=body()).status_code == 409
    assert accept(c, e).status_code == 409
    mine = c.get("/estimates?status=rejected&kind=furniture").json()
    assert e["id"] in [x["id"] for x in mine]


def test_the_quotation_shows_prices_and_never_costs(client_as):
    c, _ = client_as("manager")
    lines = [
        line(10000, piece="Cot", description="secret teak"),
        line(2000, piece="Stool", description="secret polish"),
    ]
    e = make(c, lines=lines, gst_percent="18")
    r = c.post(f"/estimates/{e['id']}/quotation")
    assert r.status_code == 201, r.text
    letter = c.get(f"/letters/{r.json()['letter_id']}").json()
    rows = [(x["description"], D(x["amount"])) for x in letter["payload"]["lines"]]
    assert rows == [("Cot", 12500), ("Stool", 2500), ("GST @ 18%", 2700)]
    assert "secret" not in str(letter["payload"])
    again = c.post(f"/estimates/{e['id']}/quotation")
    assert again.json()["letter_id"] == r.json()["letter_id"]
    assert c.get(f"/letters/{r.json()['letter_id']}/pdf").status_code == 200


def test_accepting_furniture_makes_one_order_whose_bill_shows_the_gst(client_as):
    c, _ = client_as("owner")
    e = make(c, gst_percent="18", party_phone="9000000777")
    r = accept(c, e, expected_delivery="2027-01-15")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "accepted"
    order = c.get(f"/orders/{r.json()['order_id']}").json()
    assert order["order_type"] == "custom" and order["status"] == "draft"
    assert order["customer_name"] == "Ravi"
    assert D(order["estimated_amount"]) == 42775
    assert accept(c, e).status_code == 409

    c.patch(f"/orders/{order['id']}/status", json={"status": "confirmed"})
    bill = c.post(f"/orders/{order['id']}/invoice")
    assert bill.status_code == 201, bill.text
    assert D(str(bill.json()["tax_total"])) == 6525
    assert D(str(bill.json()["total_amount"])) == 42775


def test_a_walk_in_order_needs_a_phone_number(client_as):
    c, _ = client_as("manager")
    e = make(c, kind="carving", party_phone=None)
    assert accept(c, e).status_code == 422
    assert c.get(f"/estimates/{e['id']}").json()["status"] == "open"


def test_accepting_timber_only_marks_it(client_as):
    c, _ = client_as("manager")
    r = accept(c, make(c, kind="timber"))
    assert r.status_code == 200
    assert r.json()["status"] == "accepted" and r.json()["order_id"] is None


def test_accepting_demolition_makes_the_building_or_wins_a_quoting_one(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    lines = [line(500000, section="recovered"), line(100000, section="labour")]
    e = make(c, kind="demolition", lines=lines, title="Old school")
    assert accept(c, e).status_code == 422  # which place, what kind of client
    r = accept(c, e, place_id=str(yard.id), client_kind="private")
    assert r.status_code == 200, r.text
    all_ = c.get("/demolition/buildings").json()
    b = next(x for x in all_ if x["id"] == r.json()["building_id"])
    assert (b["name"], b["status"], b["direction"]) == ("Old school", "won", "we_pay")
    assert D(b["agreed_amount"]) == 300000

    quoting = c.post(
        "/demolition/buildings",
        json={
            "name": "Mill shed",
            "client_kind": "private",
            "direction": "they_pay",
            "status": "quoting",
            "place_id": str(yard.id),
        },
    ).json()
    e = make(c, kind="demolition", lines=lines, building_id=quoting["id"])
    r = accept(c, e)
    assert r.status_code == 200, r.text
    all_ = c.get("/demolition/buildings").json()
    b = next(x for x in all_ if x["id"] == quoting["id"])
    assert (b["status"], b["direction"]) == ("won", "we_pay")
    again = make(c, kind="demolition", lines=lines, building_id=quoting["id"])
    assert accept(c, again).status_code == 409  # already won
