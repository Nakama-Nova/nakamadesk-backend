"""The timber price list: one rate per species, grade, kind and unit, and the counter's rates."""

from decimal import Decimal

from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber import receive, setup_masters


def rate(c, species, value, grade=None, form="sawn", unit="cft"):
    return c.put(
        "/timber/prices",
        json={
            "species_id": species["id"],
            "grade_id": grade["id"] if grade else None,
            "form": form,
            "unit": unit,
            "rate": value,
        },
    )


def mine(c, species):
    return [
        p for p in c.get("/timber/prices").json() if p["species_id"] == species["id"]
    ]


def test_saving_the_same_species_grade_kind_and_unit_changes_the_rate(client_as, db):
    c, _ = client_as("manager")
    sp, gr = setup_masters(c)
    assert rate(c, sp, "3000").status_code == 200
    again = rate(c, sp, "3200")
    assert again.status_code == 200 and Decimal(again.json()["rate"]) == 3200
    rate(c, sp, "3500", grade=gr)
    rate(c, sp, "1800", form="log")
    rows = mine(c, sp)
    assert len(rows) == 3
    assert rows[0]["species"] == sp["name"]
    assert c.delete(f"/timber/prices/{again.json()['id']}").status_code == 204
    assert len(mine(c, sp)) == 2


def test_the_counter_gets_the_grade_rate_else_the_any_grade_rate(client_as, db):
    c, _ = client_as("manager")
    shop = make_location(db, "Shop")
    sp, gr = setup_masters(c)
    lot = receive(c, sp, gr, shop).json()
    rate(c, sp, "3000")
    rate(c, sp, "120", unit="rft")
    rate(c, sp, "3500", grade=gr)  # this lot's grade beats the general rate
    rate(c, sp, "999", form="log", unit="piece")  # logs: not for this sawn lot
    rows = c.get(f"/sales/timber-lots?place_id={shop.id}").json()
    prices = next(r for r in rows if r["id"] == lot["id"])["prices"]
    assert {k: Decimal(str(v)) for k, v in prices.items()} == {"cft": 3500, "rft": 120}


def test_bad_rates_are_refused(client_as, db):
    c, _ = client_as("manager")
    sp, _gr = setup_masters(c)
    assert rate(c, sp, "0").status_code == 422
    assert rate(c, sp, "10", unit="tonne").status_code == 422
    unknown = {"id": "00000000-0000-0000-0000-000000000000"}
    assert rate(c, unknown, "10").status_code == 422
    assert rate(c, sp, "10", grade=unknown).status_code == 422


def test_looking_needs_no_right_to_change(client_as, db):
    c, _ = client_as("manager")
    sp, _gr = setup_masters(c)
    price = rate(c, sp, "3000").json()
    look, _ = client_as("achari")
    assert look.get("/timber/prices").status_code == 200
    assert rate(look, sp, "1").status_code == 403
    assert look.delete(f"/timber/prices/{price['id']}").status_code == 403


def test_the_price_list_prints(client_as, db):
    c, _ = client_as("manager")
    sp, _gr = setup_masters(c)
    rate(c, sp, "3000")
    r = c.get("/timber/prices.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
