"""Money by business: shop, timber depot and demolition, and the profit page's other income."""

import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal

from app.models.sale import Sale
from app.services.labour_service import today
from tests.test_demo_sale import found, sell
from tests.test_demolition import building, post
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_labour import mark, worker
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber import logs, plank, receive, saw, setup_masters

D = Decimal


def lines(c):
    day = str(today())
    r = c.get("/reports/business-lines", params={"start_date": day, "end_date": day})
    assert r.status_code == 200, r.text
    return {x["key"]: x for x in r.json()["lines"]}


def moved(before, after, key, side, label):
    return D(str(after[key][side].get(label, 0))) - D(
        str(before[key][side].get(label, 0))
    )


def profit(c):
    day = str(today())
    return c.get("/reports/profit", params={"start_date": day, "end_date": day}).json()


def test_timber_sold_shows_its_money_and_the_cost_of_the_wood(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    species, grade = setup_masters(c)
    lot = receive(c, species, grade, yard).json()  # 50 cft bought for 60,000
    before = lines(c)
    r = c.post(
        "/sales/",
        json={
            "items": [
                {
                    "timber_lot_id": lot["id"],
                    "quantity": 15,
                    "unit": "cft",
                    "rate": "2000",
                    "gst_percent": "18",
                }
            ],
            "location_id": str(yard.id),
        },
    )
    assert r.status_code == 200, r.text
    after = lines(c)
    assert moved(before, after, "timber", "income", "Billed") == 50000
    assert moved(before, after, "timber", "costs", "Cost of timber sold") == 30000
    assert moved(before, after, "shop", "income", "Billed") == 0


def test_timber_bought_counts_in_profit_but_our_own_teak_does_not(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    species, grade = setup_masters(c)
    p0, before = profit(c), lines(c)
    lot = receive(c, species, grade, yard)  # 60,000 of logs
    assert lot.status_code == 201 and lot.json()["received_on"] == str(today())
    item = found(c, building(c, yard))
    size = {
        "species_id": species["id"],
        "place_id": str(yard.id),
        "form": "sawn",
        "pieces": 1,
        "length_ft": "8",
        "width_in": "6",
        "thickness_in": "6",
        "cost_total": "9000",
    }
    r = c.post(f"/demolition/recovered/{item['id']}/to-timber", json=size)
    assert r.status_code == 201, r.text
    p1 = profit(c)
    assert D(p1["purchases"]) - D(p0["purchases"]) == 60000
    assert D(p1["timber_stock_value"]) - D(p0["timber_stock_value"]) >= 60000
    assert D(p1["months"][-1]["purchases"]) >= 60000
    assert (
        lines(c)["shop"]["costs"] == before["shop"]["costs"]
    )  # depot wood is not shop material


def test_demolition_money_in_and_out_and_nothing_is_counted_twice(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    day = str(today())
    before, p0 = lines(c), profit(c)
    ours = building(c, yard)
    theirs = building(c, yard, direction="they_pay", client_kind="private")
    post(c, ours, "payments", paid_on=day, amount="100000")
    post(c, ours, "payments", paid_on=day, amount="5000", purpose="deposit")
    post(c, ours, "costs", spent_on=day, kind="load", amount="2000")
    post(c, theirs, "payments", paid_on=day, amount="40000")
    w = worker(c, yard, name="Biz coolie")
    mark(c, w, yard, building_id=ours["id"])
    c.post("/labour/payments", json={"worker_id": w["id"], "place_id": str(yard.id)})
    post(
        c,
        ours,
        "recovered",
        kind="door",
        quantity="1",
        state="sold",
        sold_on=day,
        sold_amount="7000",
        sale_reference="R-1",
    )
    assert sell(c, yard, found(c, ours), 3000).status_code == 200
    after, p1 = lines(c), profit(c)
    assert moved(before, after, "demolition", "income", "Clearing fees") == 40000
    assert moved(before, after, "demolition", "income", "Recovered goods sold") == 7000
    assert moved(before, after, "demolition", "income", "Billed") == 3000
    assert moved(before, after, "demolition", "costs", "Buildings bought") == 100000
    assert (
        moved(before, after, "demolition", "costs", "Loads, machines and other") == 2000
    )
    assert moved(before, after, "demolition", "costs", "Coolies (days worked)") == 600
    assert (
        D(str(after["demolition"]["cost_total"]))
        - D(str(before["demolition"]["cost_total"]))
        == 102600
    )  # no deposit
    assert (
        after["shop"]["cost_total"] == before["shop"]["cost_total"]
    )  # their expenses are not the shop's too
    assert D(p1["other_income"]) - D(p0["other_income"]) == 47000
    assert D(p1["months"][-1]["other_income"]) >= 47000
    assert D(p1["profit"]) - D(p0["profit"]) == D(
        40000 + 7000 + 3000 - 100000 - 2000 - 600
    )


def test_an_expense_can_belong_to_a_business(client_as):
    c, _ = client_as("owner")
    before = lines(c)
    body = {
        "spent_on": str(today()),
        "category": "Saw blade",
        "amount": "900",
        "business": "timber",
    }
    r = c.post("/expenses/", json=body)
    assert r.status_code == 201 and r.json()["business"] == "timber", r.text
    assert c.post("/expenses/", json={**body, "business": "farm"}).status_code == 422
    assert moved(before, lines(c), "timber", "costs", "Expenses: Saw Blade") == 900


def test_only_those_who_see_reports_see_it(client, db):
    act_as(make_user(db, "worker"))
    assert client.get("/reports/business-lines").status_code == 403


def test_a_bill_after_midnight_counts_on_that_day(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    species, grade = setup_masters(c)
    lot = receive(c, species, grade, yard).json()
    before, p0 = lines(c), profit(c)
    r = c.post(
        "/sales/",
        json={
            "items": [
                {
                    "timber_lot_id": lot["id"],
                    "quantity": 1,
                    "unit": "cft",
                    "rate": "1000",
                    "gst_percent": "0",
                }
            ],
            "location_id": str(yard.id),
        },
    )
    bill = db.get(Sale, uuid.UUID(r.json()["id"]))
    # 1 a.m. in India today is still yesterday evening in the stored (UTC) stamp
    bill.created_at = datetime.combine(today() - timedelta(days=1), time(19, 30))
    db.commit()
    assert (
        moved(before, lines(c), "timber", "income", "Billed") == 1667
    )  # one piece of the lot
    assert D(profit(c)["sales"]) - D(p0["sales"]) == 1667


def test_sawing_logs_is_not_buying_them_again(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    species, grade = setup_masters(c)
    p0 = profit(c)
    lot = logs(c, species, grade, yard)  # 40,000 for 40 cft
    r = saw(c, lot, [plank(6)])
    assert r.status_code == 201, r.text
    p1 = profit(c)
    assert D(p1["purchases"]) - D(p0["purchases"]) == 40000
    stock = D(p1["timber_stock_value"]) - D(p0["timber_stock_value"])
    assert stock == 40000  # the waste's cost stays on the planks


def test_planks_sawn_from_our_own_logs_still_count_as_demolition(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    species, grade = setup_masters(c)
    item = found(c, building(c, yard))
    p0, before = profit(c), lines(c)
    log = c.post(
        f"/demolition/recovered/{item['id']}/to-timber",
        json={
            "species_id": species["id"],
            "place_id": str(yard.id),
            "form": "log",
            "pieces": 2,
            "length_ft": "10",
            "girth_in": "48",
        },
    )
    assert log.status_code == 201, log.text
    lot_id = log.json().get("timber_lot_id") or log.json()["id"]
    r = saw(c, {"id": lot_id}, [plank(6)])
    assert r.status_code == 201, r.text
    sale = c.post(
        "/sales/",
        json={
            "items": [
                {
                    "timber_lot_id": r.json()["lots"][0]["id"],
                    "quantity": 1,
                    "unit": "piece",
                    "rate": "3000",
                    "gst_percent": "18",
                }
            ],
            "location_id": str(yard.id),
        },
    )
    assert sale.status_code == 200, sale.text
    after = lines(c)
    assert moved(before, after, "demolition", "income", "Billed") == 3000
    assert moved(before, after, "timber", "income", "Billed") == 0
    assert D(profit(c)["purchases"]) == D(p0["purchases"])
