"""Demolition contracts: money both ways, costs and coolies, what came out, the statement."""

from decimal import Decimal

from app.models.expense import Expense
from app.services.labour_service import today
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_labour import mark, worker
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401

D = Decimal


def building(c, place, **over):
    body = {
        "name": "Old tahsil office",
        "client_kind": "government",
        "direction": "we_pay",
        "agreed_amount": "400000",
        "place_id": str(place.id),
        **over,
    }
    r = c.post("/demolition/buildings", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def post(c, b, what, **body):
    return c.post(f"/demolition/buildings/{b['id']}/{what}", json=body)


def statement(c, b):
    r = c.get(f"/demolition/buildings/{b['id']}/statement")
    assert r.status_code == 200, r.text
    return r.json()


def expenses(db, b):
    db.expire_all()
    return [
        e
        for e in db.query(Expense).filter(Expense.voided_at.is_(None))
        if (e.notes or "").startswith(b["code"])
    ]


def test_the_statement_adds_up_what_a_building_cost_and_gave(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    b = building(c, yard)
    assert b["code"].startswith("DM-")
    day = str(today())
    assert post(c, b, "dues", due_date=day, amount="150000").status_code == 201
    for amount in ("150000", "100000"):
        assert post(c, b, "payments", paid_on=day, amount=amount).status_code == 201
    assert (
        post(
            c, b, "payments", paid_on=day, amount="40000", purpose="deposit"
        ).status_code
        == 201
    )
    assert (
        post(
            c,
            b,
            "costs",
            spent_on=day,
            kind="load",
            amount="2000",
            vehicle_no="AP03 1234",
            trips=2,
        ).status_code
        == 201
    )
    w = worker(c, yard, name="Demo coolie")
    assert mark(c, w, yard, building_id=b["id"]).status_code == 200
    assert (
        post(
            c,
            b,
            "recovered",
            kind="beam",
            wood="burma_teak",
            quantity="118",
            unit="cft",
            estimated_value="300000",
        ).status_code
        == 201
    )
    sold = post(
        c,
        b,
        "recovered",
        kind="iron",
        quantity="3.4",
        unit="ton",
        state="sold",
        sold_on=day,
        sold_amount="120000",
        sold_tax="21600",
        sale_reference="INV-9",
    )
    assert sold.status_code == 201, sold.text
    s = statement(c, b)
    m = s["money"]
    assert (
        D(m["paid"]) == 250000
        and m["payments"] == 2
        and D(m["balance"]) == 150000
        and D(m["deposit_held"]) == 40000
    )
    assert D(s["spent"]["labour"]) == 600 and D(s["spent"]["total"]) == 2600
    assert (
        D(s["sold"]) == 120000
        and D(s["sold_tax"]) == 21600
        and D(s["yard_estimate"]) == 300000
    )
    assert D(s["cash_result"]) == D(120000 - 2600 - 250000) and D(
        s["result_with_yard"]
    ) == D(120000 - 2600 - 250000 + 300000)
    assert [(g["kind"], g["unit"]) for g in s["got"]] == [
        ("beam", "cft"),
        ("iron", "ton"),
    ]
    # the price and the load are expenses; the deposit is not
    assert sorted(e.amount for e in expenses(db, b)) == [2000, 100000, 150000]


def test_when_they_pay_us_it_is_money_in_and_not_an_expense(client_as, db):
    c, _ = client_as("owner")
    b = building(
        c,
        make_location(db, "Yard"),
        direction="they_pay",
        agreed_amount="90000",
        client_kind="private",
    )
    assert (
        post(c, b, "payments", paid_on=str(today()), amount="50000").status_code == 201
    )
    assert expenses(db, b) == [] and D(statement(c, b)["cash_result"]) == 50000
    r = c.put(
        f"/demolition/buildings/{b['id']}",
        json={
            **{k: b[k] for k in ("name", "client_kind", "agreed_amount", "place_id")},
            "direction": "we_pay",
        },
    )
    assert r.status_code == 409


def test_a_wrong_entry_is_undone_and_a_refund_cannot_exceed_the_deposit(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    day = str(today())
    p = post(c, b, "payments", paid_on=day, amount="1000").json()
    assert (
        c.post(
            f"/demolition/payments/{p['id']}/void", json={"reason": "typed twice"}
        ).status_code
        == 200
    )
    assert D(statement(c, b)["money"]["paid"]) == 0 and expenses(db, b) == []
    r = post(c, b, "payments", paid_on=day, amount="10", purpose="deposit_refund")
    assert r.status_code == 422 and "deposit" in r.json()["detail"]
    cost = post(c, b, "costs", spent_on=day, kind="machine", amount="500").json()
    assert (
        c.post(
            f"/demolition/costs/{cost['id']}/void", json={"reason": "wrong building"}
        ).status_code
        == 200
    )
    assert D(statement(c, b)["spent"]["total"]) == 0


def test_a_sale_needs_its_bill_number_and_unsold_items_carry_no_sale(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    assert (
        post(
            c,
            b,
            "recovered",
            kind="door",
            quantity="1",
            state="sold",
            sold_amount="5",
            sold_on=str(today()),
        ).status_code
        == 422
    )
    item = post(c, b, "recovered", kind="window", quantity="4", sold_amount="99").json()
    assert item["sold_amount"] is None


def test_only_the_owner_works_with_buildings(client, db):
    for role in ("manager", "worker"):
        act_as(make_user(db, role))
        assert client.get("/demolition/buildings").status_code == 403


def test_a_sale_by_weight_needs_the_weighbridge_figure(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    sale = dict(
        kind="iron",
        quantity="1",
        unit="ton",
        state="sold",
        sold_on=str(today()),
        sold_amount="100",
        sale_reference="R-1",
        sale_basis="weight",
    )
    assert post(c, b, "recovered", **sale).status_code == 422
    r = post(c, b, "recovered", weight_kg="1012.5", weigh_slip="WB-88", **sale)
    assert r.status_code == 201 and r.json()["weigh_slip"] == "WB-88"
    assert (
        post(c, b, "recovered", kind="door", quantity="1", weight_kg="5").json()[
            "weight_kg"
        ]
        is None
    )
