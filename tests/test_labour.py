"""Coolies: marking days, what is owed (daily and weekly), paying, the till, undoing, and
place rights."""

from datetime import date, timedelta
from decimal import Decimal

from app.models.expense import Expense
from app.services import labour_service as svc
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_iam_place_scope import place_manager
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401

D = Decimal


def worker(c, place, cycle="daily", rate="600", name="Ramu"):
    r = c.post(
        "/labour/workers",
        json={
            "name": name,
            "place_id": str(place.id),
            "day_rate": rate,
            "pay_cycle": cycle,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def mark(c, w, place, day=None, portion="1", **over):
    return c.put(
        "/labour/days",
        json={
            "worker_id": w["id"],
            "place_id": str(place.id),
            "work_date": str(day or svc.today()),
            "portion": portion,
            **over,
        },
    )


def pay(c, w, place, **over):
    return c.post(
        "/labour/payments",
        json={"worker_id": w["id"], "place_id": str(place.id), **over},
    )


def owed(c, w):
    return [x for x in c.get("/labour/dues").json() if x["worker_id"] == w["id"]]


def test_weekly_is_due_after_the_week_and_daily_at_once():
    wed = date(2026, 12, 2)
    assert svc.due_now("daily", wed, wed)
    assert not svc.due_now(
        "weekly", wed - timedelta(days=2), wed
    )  # this week, Wednesday
    assert svc.due_now("weekly", wed - timedelta(days=3), wed)  # last week
    assert svc.due_now("weekly", wed, date(2026, 12, 5))  # Saturday


def test_days_are_marked_owed_and_paid_as_an_expense(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    w = worker(c, yard)
    yesterday = svc.today() - timedelta(days=1)
    assert D(mark(c, w, yard, yesterday).json()["amount"]) == 600
    assert D(mark(c, w, yard, portion="0.5", extra="50").json()["amount"]) == 350
    assert (
        D(mark(c, w, yard, portion="1", rate="700").json()["amount"]) == 700
    )  # changed the same day
    [due] = owed(c, w)
    assert D(due["amount"]) == 1300 and D(due["days"]) == 2 and due["due_now"]
    assert (
        pay(c, w, yard, expected="1").status_code == 409
    )  # the screen was out of date
    p = pay(c, w, yard, expected="1300.00")
    assert p.status_code == 201, p.text
    assert D(p.json()["amount"]) == 1300 and p.json()["from_till"] is False
    assert owed(c, w) == [] and pay(c, w, yard).status_code == 409
    spent = (
        db.query(Expense)
        .filter(Expense.payee == "Ramu", Expense.voided_at.is_(None))
        .all()
    )
    assert [e.category for e in spent] == ["Casual Labour"] and spent[0].amount == 1300
    r = mark(c, w, yard, portion="1")
    assert r.status_code == 409 and "already paid" in r.json()["detail"]
    undone = c.post(
        f"/labour/payments/{p.json()['id']}/void", json={"reason": "wrong man"}
    )
    assert undone.status_code == 200 and undone.json()["voided"]
    db.expire_all()
    assert (
        db.query(Expense)
        .filter(Expense.payee == "Ramu", Expense.voided_at.is_(None))
        .count()
        == 0
    )
    assert D(owed(c, w)[0]["amount"]) == 1300


def test_cash_paid_with_the_till_open_comes_out_of_the_drawer(client_as, db):
    c, _ = client_as("owner")
    shop = make_location(db, "Counter")
    shop.has_till = True
    db.commit()
    till = c.post(
        "/pos/sessions", json={"plant_unit_id": str(shop.id), "opening_float": 2000}
    ).json()
    w = worker(c, shop, name="Sita")
    mark(c, w, shop)
    p = pay(c, w, shop).json()
    assert p["from_till"] is True

    def drawer():
        return D(c.get(f"/pos/sessions/{till['id']}").json()["report"]["expected_cash"])

    assert drawer() == 1400
    c.post(f"/labour/payments/{p['id']}/void", json={"reason": "not paid yet"})
    assert drawer() == 2000


def test_marking_rules(client_as, db):
    c, _ = client_as("owner")
    a, b = make_location(db, "A"), make_location(db, "B")
    w = worker(c, a)
    assert mark(c, w, a, svc.today() + timedelta(days=1)).status_code == 422
    assert mark(c, w, a, portion="1.5").status_code == 200
    r = mark(c, w, b, portion="1")
    assert r.status_code == 422 and "elsewhere" in r.json()["detail"]
    sheet = c.get(
        "/labour/sheet", params={"place_id": str(a.id), "date": str(svc.today())}
    ).json()
    assert D(sheet[0]["day"]["portion"]) == D("1.5")
    assert mark(c, w, a, portion="0").json() is None and owed(c, w) == []


def test_a_place_manager_works_only_their_own_place(client, db):
    mine, other = make_location(db, "Mine"), make_location(db, "Other")
    act_as(make_user(db, "owner"))
    theirs = worker(client, other, name="Other man")
    act_as(place_manager(db, client, mine))
    w = worker(client, mine)
    assert mark(client, w, mine).status_code == 200
    assert mark(client, theirs, other).status_code == 403
    assert [x["name"] for x in client.get("/labour/workers").json()] == ["Ramu"]
    assert (
        client.get(
            "/labour/sheet",
            params={"place_id": str(other.id), "date": str(svc.today())},
        ).status_code
        == 403
    )
    act_as(make_user(db, "worker"))
    assert client.get("/labour/workers").status_code == 403


def test_the_month_register_prints_for_a_place(auth_client, db):
    place = make_location(db, "Yard")
    ramu = worker(auth_client, place, name="Ramu <A> & Co")
    mark(auth_client, ramu, place, portion="1")
    mark(auth_client, ramu, place, day=svc.today() - timedelta(days=1), portion="0.5")
    sheet = auth_client.get("/labour/register.pdf", params={"place_id": str(place.id)})
    assert sheet.status_code == 200 and sheet.content.startswith(b"%PDF")
    empty = auth_client.get(
        "/labour/register.pdf",
        params={"place_id": str(place.id), "month": "2020-02"},
    )
    assert empty.status_code == 200 and empty.content.startswith(b"%PDF")
    bad = {"place_id": str(place.id), "month": "2020-13"}
    assert auth_client.get("/labour/register.pdf", params=bad).status_code == 422
    nowhere = {"place_id": "00000000-0000-0000-0000-000000000000"}
    assert auth_client.get("/labour/register.pdf", params=nowhere).status_code == 404


def test_the_staff_muster_roll_prints_for_a_month(auth_client, db):
    me = make_user(db, "worker")  # not the user other tests mark today
    day = svc.today().isoformat()
    first = auth_client.post(
        "/attendance/",
        json={
            "user_id": str(me.id),
            "date": day,
            "status": "present",
            "daily_wage": 100,
        },
    )
    assert first.status_code == 200, first.text
    sheet = auth_client.get("/attendance/register.pdf")
    assert sheet.status_code == 200 and sheet.content.startswith(b"%PDF")
    empty = auth_client.get("/attendance/register.pdf", params={"month": "2020-02"})
    assert empty.status_code == 200 and empty.content.startswith(b"%PDF")
    assert auth_client.get("/attendance/register.pdf", params={"month": "2020-13"}).status_code == 422  # fmt: skip
