"""Partners in a building: fixed shares of the result, their money, and the ledger."""

from datetime import date
from decimal import Decimal

from sqlalchemy import text

from app.finance import projector, service
from tests.test_demolition import building, post
from tests.test_finance_projector import entries_of, lines
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401

D = Decimal


def partner(c, b, name="Ravi", share="40"):
    return post(c, b, "partners", name=name, share_percent=share)


def give(c, partner_id, amount, direction="in", on="1957-03-02"):
    return c.post(
        f"/demolition/partners/{partner_id}/money",
        json={
            "paid_on": on,
            "amount": amount,
            "direction": direction,
            "method": "upi",
        },
    )


def test_each_partner_gets_their_percent_and_the_balance_says_who_owes(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"), agreed_amount="100000")
    paid = post(
        c, b, "payments", paid_on="1957-03-01", amount="100000", purpose="price"
    )
    assert paid.status_code == 201, paid.text  # nothing sold yet: a loss of 1,00,000
    r = partner(c, b)
    assert r.status_code == 201, r.text
    pid = r.json()["partners"][0]["id"]
    assert partner(c, b, "Too much", "60").status_code == 422  # nothing left for us

    assert give(c, pid, "50000").status_code == 201
    view = give(c, pid, "5000", "out").json()
    p = view["partners"][0]
    assert D(view["result"]) == D("-100000")
    assert D(p["share"]) == D("-40000") and D(view["our_share"]) == D("-60000")
    assert D(view["our_percent"]) == D("60")
    assert D(p["balance"]) == D("5000")  # 50,000 in - 5,000 back - 40,000 loss

    # money on record keeps the partner and the building
    assert c.delete(f"/demolition/partners/{pid}").status_code == 409
    assert c.delete(f"/demolition/buildings/{b['id']}").status_code == 409
    wrong = view["money"][1]["id"]
    undone = c.post(
        f"/demolition/partner-money/{wrong}/void", json={"reason": "typed twice"}
    )
    assert undone.status_code == 200, undone.text
    assert D(undone.json()["partners"][0]["balance"]) == D("10000")


def test_partner_money_is_held_for_them_not_counted_as_income(client_as, db):
    service.ensure_chart(db)
    db.execute(text("UPDATE finance_settings SET closed_through = NULL"))
    db.commit()
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    pid = partner(c, b).json()["partners"][0]["id"]
    view = give(c, pid, "20000", "in", "1957-04-01").json()
    view = give(c, pid, "3000", "out", "1957-04-02").json()
    projector.project(db, date_from=date(1957, 4, 1), date_to=date(1957, 4, 30))
    came, went = (
        entries_of(db, "demo_partner_money", m["id"])[-1] for m in view["money"]
    )
    big, small, zero = D("20000"), D("3000"), D("0")
    assert lines(db, came) == {("1010", big, zero), ("2500", zero, big)}
    assert lines(db, went) == {("2500", small, zero), ("1010", zero, small)}


def test_only_the_owner_sees_partners(client, db):
    act_as(make_user(db, "worker"))
    assert (
        client.get(
            "/demolition/buildings/00000000-0000-0000-0000-000000000000/partners"
        ).status_code
        == 403
    )
