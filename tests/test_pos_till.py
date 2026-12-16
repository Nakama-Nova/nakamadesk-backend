"""POS till sessions: open, cash in and out, the X-report, close with a count, the frozen
Z-report, and who may do what and where."""

from decimal import Decimal

from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_iam_place_scope import place_manager
from tests.test_locations_stock import (  # noqa: F401
    make_item,
    make_location,
    only_my_locations,
)


def D(v):
    return Decimal(str(v))


def sell(client, item, place, qty=1, method="cash", **extra):
    r = client.post(
        "/sales/",
        json={
            "items": [{"item_id": str(item.id), "quantity": qty}],
            "location_id": str(place.id),
            "payment_status": "paid",
            "payment_method": method,
            **extra,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def open_till(client, place, float_=500):
    r = client.post(
        "/pos/sessions", json={"plant_unit_id": str(place.id), "opening_float": float_}
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_a_day_at_the_counter_from_open_to_z_report(client_as, db):
    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    item = make_item(db, stock=50)  # selling price 100.00, no GST
    till = open_till(c, shop, 500)
    assert till["status"] == "open" and D(till["opening_float"]) == 500

    sell(c, item, shop, qty=2, method="cash")  # 200 cash
    sell(c, item, shop, qty=1, method="upi")  # 100 upi
    sell(c, item, shop, qty=3, method="cash")  # 300 cash
    assert (
        c.post(
            f"/pos/sessions/{till['id']}/cash",
            json={"kind": "pay_in", "amount": 50, "reason": "float top-up"},
        ).status_code
        == 200
    )
    r = c.post(
        f"/pos/sessions/{till['id']}/cash",
        json={"kind": "pay_out", "amount": 20, "reason": "tea and sugar"},
    )
    assert r.status_code == 200
    x = r.json()["report"]  # the live X-report
    assert x["sales_count"] == 3 and D(x["sales_total"]) == 600
    assert (
        D(x["cash_received"]) == 500 and D(x["pay_in"]) == 50 and D(x["pay_out"]) == 20
    )
    assert D(x["expected_cash"]) == 500 + 500 + 50 - 20  # float + cash + in - out
    methods = {m["method"]: m for m in x["by_method"]}
    assert (
        D(methods["cash"]["received"]) == 500 and D(methods["upi"]["received"]) == 100
    )

    # the drawer is short by 10: a note is required
    short = {"counted_cash": "1020.00"}
    miss = c.post(f"/pos/sessions/{till['id']}/close", json=short)
    assert miss.status_code == 422 and "short by 10" in miss.json()["detail"]
    assert (
        c.get(f"/pos/sessions/{till['id']}").json()["status"] == "open"
    )  # nothing half-closed
    z = c.post(
        f"/pos/sessions/{till['id']}/close",
        json={**short, "note": "wrong change given"},
    )
    assert z.status_code == 200, z.text
    z = z.json()
    assert (
        z["status"] == "closed"
        and D(z["variance"]) == -10
        and D(z["expected_cash"]) == 1030
    )
    assert D(z["report"]["sales_total"]) == 600

    # frozen: a sale after closing does not change it, and a closed till takes no cash
    sell(c, item, shop, qty=1)
    again = c.get(f"/pos/sessions/{till['id']}").json()
    assert (
        D(again["report"]["sales_total"]) == 600 and again["report"]["sales_count"] == 3
    )
    assert (
        c.post(
            f"/pos/sessions/{till['id']}/cash",
            json={"kind": "pay_in", "amount": 5, "reason": "late"},
        ).status_code
        == 409
    )
    assert (
        c.post(
            f"/pos/sessions/{till['id']}/close", json={"counted_cash": "0"}
        ).status_code
        == 409
    )
    # a new shift can start
    assert open_till(c, shop, 100)["status"] == "open"


def test_a_cash_refund_comes_out_of_the_drawer(client_as, db):
    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    item = make_item(db, stock=50)
    till = open_till(c, shop, 0)
    sale = sell(c, item, shop, qty=3, method="cash")  # 300 in
    line = c.get(f"/sales/{sale['id']}/items").json()[0]
    ret = c.post(
        f"/sales/{sale['id']}/returns",
        json={
            "items": [{"sale_item_id": line["id"], "quantity": 1}],
            "reason": "scratched",
            "refund_method": "cash",
        },
    )
    assert ret.status_code == 200, ret.text
    x = c.get(f"/pos/sessions/{till['id']}").json()["report"]
    assert D(x["cash_refunded"]) == 100 and D(x["expected_cash"]) == 200


def test_one_open_till_per_place_and_the_place_needs_a_till(client_as, db):
    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    plant = make_location(db, "Yard")  # a plant has no till
    open_till(c, shop)
    again = c.post(
        "/pos/sessions", json={"plant_unit_id": str(shop.id), "opening_float": 0}
    )
    assert again.status_code == 409 and "already open" in again.json()["detail"]
    assert (
        c.post(
            "/pos/sessions", json={"plant_unit_id": str(plant.id), "opening_float": 0}
        ).status_code
        == 422
    )
    cur = c.get("/pos/sessions/current", params={"plant_unit_id": str(shop.id)})
    assert cur.json()["status"] == "open"
    assert (
        c.get("/pos/sessions/current", params={"plant_unit_id": str(plant.id)}).json()
        is None
    )


def test_the_count_by_notes_must_add_up(client_as, db):
    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    till = open_till(c, shop, 500)
    bad = c.post(
        f"/pos/sessions/{till['id']}/close",
        json={"counted_cash": "500", "count_breakdown": {"500": 2}},
    )
    assert bad.status_code == 422
    ok = c.post(
        f"/pos/sessions/{till['id']}/close",
        json={"counted_cash": "500", "count_breakdown": {"500": 1}},
    )
    assert (
        ok.status_code == 200
        and D(ok.json()["variance"]) == 0
        and ok.json()["count_breakdown"] == {"500": 1}
    )


def test_who_may_do_what(client_as, db):
    shop = make_location(db, "Shop", kind="shop")
    c, cashier = client_as("sales")
    till = open_till(c, shop, 100)  # the sales desk can open and see its own
    assert c.get(f"/pos/sessions/{till['id']}").status_code == 200
    cash = {"kind": "pay_out", "amount": 10, "reason": "petty cash"}
    assert (
        c.post(f"/pos/sessions/{till['id']}/cash", json=cash).status_code == 403
    )  # not a desk job
    assert c.get("/pos/sessions").status_code == 403  # the list is for managers
    other, _ = client_as("sales")  # another cashier cannot see or close it
    assert other.get(f"/pos/sessions/{till['id']}").status_code == 403
    assert (
        other.post(
            f"/pos/sessions/{till['id']}/close", json={"counted_cash": "100"}
        ).status_code
        == 403
    )
    boss, _ = client_as("manager")  # a manager can do all of it
    assert boss.post(f"/pos/sessions/{till['id']}/cash", json=cash).status_code == 200
    assert any(s["id"] == till["id"] for s in boss.get("/pos/sessions").json())
    assert (
        boss.post(
            f"/pos/sessions/{till['id']}/close", json={"counted_cash": "90"}
        ).status_code
        == 200
    )
    worker, _ = client_as("worker")
    assert (
        worker.post(
            "/pos/sessions", json={"plant_unit_id": str(shop.id), "opening_float": 0}
        ).status_code
        == 403
    )


def test_a_place_manager_works_only_at_their_own_till(client, db):
    mine = make_location(db, "Shop", kind="shop")
    theirs = make_location(db, "Shop", kind="shop")
    act_as(place_manager(db, client, mine))
    assert (
        client.post(
            "/pos/sessions", json={"plant_unit_id": str(theirs.id), "opening_float": 0}
        ).status_code
        == 403
    )
    till = open_till(client, mine, 0)
    assert (
        client.get("/pos/sessions", params={"plant_unit_id": str(theirs.id)}).json()
        == []
    )
    act_as(make_user(db, "manager"))
    open_till(client, theirs, 0)
    ids = {s["id"] for s in client.get("/pos/sessions").json()}
    assert till["id"] in ids
    act_as(place_manager(db, client, mine))
    ids = {s["plant_unit_id"] for s in client.get("/pos/sessions").json()}
    assert str(theirs.id) not in ids and str(mine.id) in ids


def _post_sale(client, item, place, **extra):
    return client.post(
        "/sales/",
        json={
            "items": [{"item_id": str(item.id), "quantity": 1}],
            "location_id": str(place.id),
            "payment_status": "paid",
            "payment_method": "cash",
            **extra,
        },
    )


def test_a_place_that_requires_a_till_refuses_bills_until_a_shift_is_open(
    client_as, db
):
    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    other = make_location(db, "Shop", kind="shop")  # no switch: never blocked
    item = make_item(db, stock=50)
    shop.require_till = True
    db.commit()
    blocked = _post_sale(c, item, shop)
    assert (
        blocked.status_code == 409
        and "Open it before selling" in blocked.json()["detail"]
    )
    assert _post_sale(c, item, other).status_code == 200
    till = open_till(c, shop, 0)
    assert _post_sale(c, item, shop).status_code == 200
    # an online order is not a counter sale
    c.post(
        f"/pos/sessions/{till['id']}/close", json={"counted_cash": "100", "note": "x"}
    )
    assert _post_sale(c, item, shop).status_code == 409
    assert _post_sale(c, item, shop, order_type="online").status_code == 200
    shop.require_till = False
    db.commit()
    assert _post_sale(c, item, shop).status_code == 200


def test_a_resent_bill_is_not_blocked_by_a_till_that_closed_since(client_as, db):
    import uuid

    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    item = make_item(db, stock=50)
    shop.require_till = True
    db.commit()
    till = open_till(c, shop, 0)
    key = str(uuid.uuid4())
    first = _post_sale(c, item, shop, client_id=key)
    assert first.status_code == 200
    c.post(
        f"/pos/sessions/{till['id']}/close", json={"counted_cash": "100", "note": "x"}
    )
    again = _post_sale(
        c, item, shop, client_id=key
    )  # the phone retried after a timeout
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]


def test_the_switch_is_set_through_the_place_and_needs_a_till(client_as):
    c, _ = client_as("owner")
    base = {
        "name": f"Counter {uuid_hex()}",
        "code": uuid_hex()[:8],
        "latitude": 12.9,
        "longitude": 77.5,
        "radius_m": 30,
        "kind": "shop",
    }
    no_till = c.post(
        "/plant-units/", json={**base, "has_till": False, "require_till": True}
    )
    assert no_till.status_code == 422
    made = c.post(
        "/plant-units/", json={**base, "has_till": True, "require_till": True}
    )
    assert made.status_code == 201 and made.json()["require_till"] is True
    # an update that leaves it out keeps it; false turns it off
    keep = c.put(f"/plant-units/{made.json()['id']}", json=base)
    assert keep.json()["require_till"] is True
    off = c.put(
        f"/plant-units/{made.json()['id']}", json={**base, "require_till": False}
    )
    assert off.json()["require_till"] is False


def uuid_hex():
    import uuid

    return uuid.uuid4().hex


# --- money taken on orders (advances, balances) --------------------------------------


def make_order(client, amount=1000):
    r = client.post(
        "/orders/",
        json={
            "items": [{"item_name": "Teak swing", "quantity": 1, "unit_price": amount}],
            "estimated_amount": amount,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def take(client, order, amount, method="cash", **extra):
    r = client.post(
        f"/orders/{order['id']}/payments",
        json={"amount": amount, "method": method, **extra},
    )
    assert r.status_code == 201, r.text
    return r.json()


def x_report(client, till):
    return client.get(f"/pos/sessions/{till['id']}").json()["report"]


def test_money_taken_on_an_order_is_in_the_drawer(client_as, db):
    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    item = make_item(db, stock=50)
    order = make_order(c)
    take(c, order, 50)  # before the shift: not this till's money
    till = open_till(c, shop, 500)

    sell(c, item, shop, qty=1)  # 100 cash on a bill
    take(c, order, 200)  # the app names no place: the Shop, as for a bill
    take(c, order, 300, method="upi")

    x = x_report(c, till)
    assert D(x["cash_received"]) == 300 and D(x["expected_cash"]) == 800
    methods = {m["method"]: m for m in x["by_method"]}
    assert D(methods["cash"]["received"]) == 300 and methods["cash"]["count"] == 2
    assert D(methods["upi"]["net"]) == 300 and methods["upi"]["count"] == 1

    z = c.post(f"/pos/sessions/{till['id']}/close", json={"counted_cash": "800"})
    assert z.status_code == 200, z.text  # no false surplus, so no note asked for
    assert D(z.json()["variance"]) == 0


def test_order_money_counts_only_at_the_place_that_took_it(client_as, db):
    c, _ = client_as("manager")
    first = make_location(db, "Shop", kind="shop")
    second = make_location(db, "Shop", kind="shop")
    a, b = open_till(c, first, 0), open_till(c, second, 0)
    take(c, make_order(c), 200, location_id=str(second.id))
    assert D(x_report(c, a)["expected_cash"]) == 0
    assert D(x_report(c, b)["expected_cash"]) == 200

    bad = c.post(
        f"/orders/{make_order(c)['id']}/payments",
        json={"amount": 10, "location_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert bad.status_code == 400 and "location" in bad.json()["detail"]


def test_a_voided_order_payment_leaves_the_drawer(client_as, db):
    owner, _ = client_as("owner")
    shop = make_location(db, "Shop", kind="shop")
    till = open_till(owner, shop, 0)
    order = make_order(owner)
    take(owner, order, 200)
    wrong = take(owner, order, 70)["payments"][-1]
    r = owner.post(
        f"/orders/{order['id']}/payments/{wrong['id']}/void",
        json={"reason": "typed twice"},
    )
    assert r.status_code == 200, r.text
    x = x_report(owner, till)
    assert D(x["cash_received"]) == 200 and x["by_method"][0]["count"] == 1


def test_order_money_is_counted_once_after_the_order_is_billed(client_as, db):
    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    till = open_till(c, shop, 0)
    order = make_order(c)
    take(c, order, 400)
    assert (
        c.patch(
            f"/orders/{order['id']}/status", json={"status": "confirmed"}
        ).status_code
        == 200
    )
    bill = c.post(f"/orders/{order['id']}/invoice", json={})
    assert bill.status_code == 201, bill.text
    assert D(x_report(c, till)["cash_received"]) == 400

    take(c, order, 600)  # the balance, after the bill
    again = c.post(
        f"/sales/{bill.json()['id']}/payments", json={"amount": 1, "method": "cash"}
    )
    assert again.status_code == 409  # a second way in would count it twice
    x = x_report(c, till)
    assert D(x["cash_received"]) == 1000 and D(x["expected_cash"]) == 1000


def test_cash_on_a_cancelled_order_is_flagged(client_as, db):
    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    till = open_till(c, shop, 0)
    order = make_order(c)
    take(c, order, 150)
    r = c.patch(f"/orders/{order['id']}/status", json={"status": "cancelled"})
    assert r.status_code == 200, r.text
    x = x_report(c, till)
    assert D(x["cancelled_with_payments"]) == 150
    assert D(x["expected_cash"]) == 150  # still in the drawer until paid out


def order_of(client, item, qty=2):
    r = client.post(
        "/orders/",
        json={
            "items": [{"item_id": str(item.id), "quantity": qty, "unit_price": 100}],
            "estimated_amount": 100 * qty,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def bill_the_order(client, order, **body):
    assert (
        client.patch(
            f"/orders/{order['id']}/status", json={"status": "confirmed"}
        ).status_code
        == 200
    )
    return client.post(f"/orders/{order['id']}/invoice", json=body)


def test_a_bill_made_from_an_order_is_sold_at_a_place_and_in_its_till(client_as, db):
    from app.services import stock_location_service

    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    item = make_item(db, stock=50)
    till = open_till(c, shop, 0)
    order = order_of(c, item)
    take(c, order, 200)

    bill = bill_the_order(c, order)
    assert bill.status_code == 201, bill.text
    assert bill.json()["location_id"] == str(shop.id)
    x = x_report(c, till)
    assert x["sales_count"] == 1 and D(x["sales_total"]) == 200
    assert D(x["cash_received"]) == 200  # the money is still counted once
    # the goods left, and will come back, at the same place
    level = lambda: stock_location_service.level_at(  # noqa: E731
        db, shop.id, item_id=item.id
    )
    db.expire_all()
    assert level() == -2


def test_a_cash_refund_on_an_order_bill_comes_out_of_the_drawer(client_as, db):
    from app.services import stock_location_service

    c, _ = client_as("manager")
    shop = make_location(db, "Shop", kind="shop")
    item = make_item(db, stock=50)
    till = open_till(c, shop, 0)
    order = order_of(c, item)
    take(c, order, 200)
    bill = bill_the_order(c, order).json()
    line = c.get(f"/sales/{bill['id']}/items").json()[0]
    ret = c.post(
        f"/sales/{bill['id']}/returns",
        json={
            "items": [{"sale_item_id": line["id"], "quantity": 1}],
            "reason": "scratched",
            "refund_method": "cash",
        },
    )
    assert ret.status_code == 200, ret.text
    x = x_report(c, till)
    assert D(x["cash_refunded"]) == 100 and D(x["expected_cash"]) == 100
    db.expire_all()
    assert stock_location_service.level_at(db, shop.id, item_id=item.id) == -1


def test_an_order_bill_can_be_made_at_a_named_place(client_as, db):
    c, _ = client_as("manager")
    first = make_location(db, "Shop", kind="shop")
    second = make_location(db, "Shop", kind="shop")
    item = make_item(db, stock=50)
    till = open_till(c, second, 0)
    order = order_of(c, item, qty=1)
    bill = bill_the_order(c, order, location_id=str(second.id))
    assert bill.status_code == 201, bill.text
    assert bill.json()["location_id"] == str(second.id)
    assert x_report(c, till)["sales_count"] == 1
    bad = bill_the_order(
        c,
        order_of(c, item, qty=1),
        location_id="00000000-0000-0000-0000-000000000000",
    )
    assert bad.status_code == 400 and first.id != second.id
