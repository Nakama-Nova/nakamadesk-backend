"""Entering new statutory figures: PF / ESI rates and a state's professional tax table."""

from decimal import Decimal

from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_pt_states import seed
from tests.test_statutory import body

D = Decimal


def month(c, who, m):
    r = c.get(
        "/statutory/preview",
        params={"user_id": str(who.id), "month": m, "paid_days": "28"},
    )
    assert r.status_code == 200, r.text
    return r.json()


def person(c, db, state):
    who = make_user(db, "worker")
    pay = body(
        basic="40000",
        da="0",
        hra="0",
        other_allowance="0",
        effective_from="2026-01-01",
        pt_state=state,
    )
    assert c.put(f"/statutory/structure/{who.id}", json=pay).status_code == 200
    return who


def rates(c, from_date, values):
    return c.put("/statutory/rates", json={"from_date": from_date, "rates": values})


def test_a_new_ceiling_applies_from_its_month_and_the_past_keeps_the_old(client, db):
    seed(db)
    act_as(make_user(db, "owner"))
    who = person(client, db, None)
    before = D(month(client, who, "2027-02")["pf"]["wage"])
    assert rates(client, "2026-10-01", {"pf.wage_ceiling": "25000"}).status_code == 200
    assert D(month(client, who, "2027-02")["pf"]["wage"]) > before
    assert D(month(client, who, "2026-02")["pf"]["wage"]) == before
    # the same date again corrects that entry
    rates(client, "2026-10-01", {"pf.wage_ceiling": "30000"})
    assert D(month(client, who, "2027-02")["pf"]["wage"]) == 30000


def test_bad_rates_are_refused_in_words(client, db):
    seed(db)
    act_as(make_user(db, "owner"))
    for when, values, words in (
        ("2026-10-15", {"pf.wage_ceiling": 1}, "1st"),
        ("2026-10-01", {"pf.bonus": 1}, "not a statutory rate"),
        ("2026-10-01", {"pf.employee_pct": 120}, "between 0 and 100"),
        ("2026-10-01", {"esi.wage_ceiling": 0}, "more than zero"),
    ):
        r = rates(client, when, values)
        assert r.status_code == 422 and words in r.json()["detail"], r.text


def slab(lo, hi, amount):
    return {"min_amount": lo, "max_amount": hi, "amount": amount}


def table(**over):
    return {
        "state": "Andhra Pradesh",
        "from_date": "2027-01-01",
        "period_months": 1,
        "collect_months": [],
        "slabs": [slab(0, 30000, 0), slab("30000.01", None, 250)],
        **over,
    }


def tax(c, who, m):
    return D(month(c, who, m)["professional_tax"])


def test_a_new_slab_table_takes_over_from_its_month(client, db):
    seed(db)
    act_as(make_user(db, "owner"))
    who = person(client, db, "Andhra Pradesh")
    assert tax(client, who, "2026-12") == 200
    r = client.put("/statutory/pt-slabs", json=table())
    assert r.status_code == 200, r.text
    assert tax(client, who, "2026-12") == 200 and tax(client, who, "2027-02") == 250
    got = client.get("/statutory/pt-slabs", params={"state": "Andhra Pradesh"}).json()
    assert got["from_date"] == "2027-01-01" and len(got["slabs"]) == 2
    # an earlier table added afterwards gives way when the later one starts
    early = table(from_date="2026-06-01", slabs=[slab(0, None, 99)])
    assert client.put("/statutory/pt-slabs", json=early).status_code == 200
    assert tax(client, who, "2026-12") == 99 and tax(client, who, "2027-02") == 250
    assert tax(client, who, "2026-02") == 200


def test_slab_tables_with_holes_are_refused(client, db):
    seed(db)
    act_as(make_user(db, "owner"))
    for over, words in (
        ({"slabs": [slab(100, None, 1)]}, "start at 0"),
        ({"slabs": [slab(0, 10, 1), slab(50, None, 2)]}, "just above"),
        ({"slabs": [slab(0, 10, 1)]}, "empty"),
        ({"period_months": 6, "collect_months": [8]}, "two months"),
        ({"period_months": 3}, "monthly or half-yearly"),
    ):
        r = client.put("/statutory/pt-slabs", json=table(**over))
        assert r.status_code == 422 and words in r.json()["detail"], r.text


def test_only_the_owner_changes_the_figures(client, db):
    seed(db)
    act_as(make_user(db, "manager"))
    assert rates(client, "2026-10-01", {"pf.wage_ceiling": 1}).status_code == 403
    assert client.put("/statutory/pt-slabs", json=table()).status_code == 403
    got = client.get("/statutory/pt-slabs", params={"state": "Tamil Nadu"}).json()
    assert got["period_months"] == 6
