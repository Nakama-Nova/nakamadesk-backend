"""What came out of a building: into the timber depot, sold on a bill, and instalment mail."""

from datetime import datetime, timedelta
from decimal import Decimal

from app.models.office import OwnerMail
from app.services import owner_alerts
from app.services.labour_service import today
from tests.test_demolition import building, post, statement
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber import setup_masters

D = Decimal


def found(c, b, **over):
    body = {
        "kind": "iron",
        "quantity": "3",
        "unit": "ton",
        "estimated_value": "90000",
        "state": "in_yard",
        **over,
    }
    r = post(c, b, "recovered", **body)
    assert r.status_code == 201, r.text
    return r.json()


def sell(c, place, item, price, **over):
    line = {"demo_item_id": item["id"], "quantity": 1, "rate": str(price), **over}
    return c.post(
        "/sales/",
        json={
            "items": [line],
            "location_id": str(place.id),
            "payment_status": "paid",
            "payment_method": "cash",
        },
    )


def test_part_of_the_iron_is_sold_by_weight_and_the_rest_stays(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    b = building(c, yard)
    item = found(c, b)
    r = sell(
        c,
        yard,
        item,
        34000,
        demo_qty="1",
        sale_basis="weight",
        weight_kg="1012",
        weigh_slip="WB-9",
    )
    assert r.status_code == 200, r.text
    bill = r.json()
    assert D(bill["total_amount"]) == 34000 and D(bill["tax_total"]) == 0
    assert "1012 kg (slip WB-9)" in bill["items"][0]["item_name"]
    s = statement(c, b)
    rows = sorted(s["recovered"], key=lambda x: x["state"])
    assert [(x["state"], D(x["quantity"])) for x in rows] == [
        ("in_yard", 2),
        ("sold", 1),
    ]
    assert D(s["sold"]) == 34000 and D(s["yard_estimate"]) == 60000
    assert rows[1]["sale_reference"] == bill["invoice_number"]
    # the sold part cannot be edited away, or returned; deleting the bill unsells it
    edit = {k: rows[1][k] for k in ("kind", "quantity", "unit", "estimated_value")}
    assert c.put(f"/demolition/recovered/{rows[1]['id']}", json=edit).status_code == 409
    back = c.post(
        f"/sales/{bill['id']}/returns",
        json={
            "items": [{"sale_item_id": bill["items"][0]["id"], "quantity": 1}],
            "reason": "x",
            "refund_method": "cash",
        },
    )
    assert back.status_code == 422
    assert (
        c.delete(f"/sales/{bill['id']}", params={"reason": "wrong price"}).status_code
        == 200
    )
    db.expire_all()  # requests here share one session; the server gives each its own
    s = statement(c, b)
    assert D(s["sold"]) == 0 and D(s["yard_estimate"]) == 90000


def test_it_cannot_be_sold_twice_or_beyond_what_there_is(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    item = found(c, building(c, yard), kind="simhadwaram", quantity="1", unit="pc")
    assert sell(c, yard, item, 100, demo_qty="2").status_code == 422
    assert sell(c, yard, item, 60000, demo_gst="18").json()["tax_total"] == "10800.00"
    assert sell(c, yard, item, 1).status_code == 409
    assert sell(c, yard, item, 1, sale_basis="weight").status_code == 422


def test_teak_goes_to_the_depot_and_what_it_fetches_counts_on_the_building(
    client_as, db
):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    b = building(c, yard)
    item = found(
        c,
        b,
        kind="beam",
        wood="burma_teak",
        quantity="30",
        unit="pc",
        estimated_value="60000",
    )
    species, grade = setup_masters(c)
    r = c.post(
        f"/demolition/recovered/{item['id']}/to-timber",
        json={
            "species_id": species["id"],
            "form": "sawn",
            "length_ft": 10,
            "width_in": 12,
            "thickness_in": 2,
            "pieces": 30,
            "place_id": str(yard.id),
        },
    )
    assert r.status_code == 201, r.text
    lot = r.json()
    assert lot["pieces"] == 30 and D(lot["cft"]) == 50
    s = statement(c, b)
    assert (
        s["recovered"][0]["state"] == "in_depot"
        and D(s["yard_estimate"]) == 60000
        and D(s["sold"]) == 0
    )
    sold = c.post(
        "/sales/",
        json={
            "items": [
                {
                    "timber_lot_id": lot["id"],
                    "quantity": 15,
                    "unit": "cft",
                    "rate": "2000",
                }
            ],
            "location_id": str(yard.id),
        },
    )
    assert sold.status_code == 200, sold.text
    s = statement(c, b)
    assert D(s["sold"]) == 50000 and D(s["yard_estimate"]) == 30000
    again = c.post(
        f"/demolition/recovered/{item['id']}/to-timber",
        json={
            "species_id": species["id"],
            "form": "log",
            "length_ft": 1,
            "girth_in": 10,
            "pieces": 1,
            "place_id": str(yard.id),
        },
    )
    assert again.status_code == 409


def test_a_cashier_without_demolition_rights_cannot_sell_it(client, db):
    yard = make_location(db, "Yard")
    act_as(make_user(db, "owner"))
    item = found(client, building(client, yard))
    act_as(make_user(db, "sales"))
    assert sell(client, yard, item, 5).status_code == 403
    assert client.get("/demolition/for-sale").status_code == 403
    act_as(make_user(db, "owner"))
    assert any(
        x["id"] == item["id"]
        for x in client.get("/demolition/for-sale", params={"q": "iron"}).json()
    )


def test_instalments_are_reminded_once_before_and_once_after(client_as, db):
    db.query(OwnerMail).delete()
    db.commit()
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    now = datetime.combine(today(), datetime.min.time()).replace(
        hour=9, tzinfo=owner_alerts.IST
    )
    for days, amount in ((-1, "1000"), (2, "2000"), (30, "4000")):
        assert (
            post(
                c,
                b,
                "dues",
                due_date=str(today() + timedelta(days=days)),
                amount=amount,
            ).status_code
            == 201
        )
    post(
        c, b, "payments", paid_on=str(today()), amount="1500"
    )  # covers the first, and 500 of the second

    def mine():
        rows = db.query(OwnerMail).filter(OwnerMail.kind == "instalment")
        return [m for m in rows if b["code"] in m.subject]

    owner_alerts._instalments(db, now.date())
    owner_alerts._instalments(db, now.date())
    db.commit()
    assert [m.subject for m in mine()] == [
        f"[Vriksha] {b['code']}: Rs. 1500.00 to pay soon"
    ]
    owner_alerts._instalments(db, now.date() + timedelta(days=5))
    db.commit()
    assert len(mine()) == 2 and any("overdue" in m.subject for m in mine())
