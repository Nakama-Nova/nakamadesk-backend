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


def terms(c, b, name, kind, **more):
    return post(c, b, "partners", name=name, kind=kind, **more)


def ours(c, b, amount, on="1958-01-02"):
    return post(
        c, b, "our-money", paid_on=on, amount=amount, direction="in", method="cash"
    )


def test_partners_by_money_put_in_split_in_proportion_and_a_lender_gets_no_share(
    client_as, db
):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"), agreed_amount="100000")
    post(c, b, "payments", paid_on="1958-01-01", amount="100000", purpose="price")
    ravi = terms(c, b, "Ravi", "invested").json()["partners"][0]["id"]
    assert partner(c, b, "Mix", "10").status_code == 422  # not both ways at once
    lender = terms(c, b, "Sita", "debt")
    assert lender.status_code == 201, lender.text
    sita = lender.json()["partners"][1]["id"]
    give(c, ravi, "10000", on="1958-01-02")
    view = give(c, sita, "25000", on="1958-01-02").json()
    assert view["basis"] == "invested" and view["our_money_missing"] is True

    view = ours(c, b, "30000").json()
    first, second = view["partners"]
    assert D(view["our_invested"]) == D("30000") and not view["our_money_missing"]
    assert D(first["share_percent"]) == D("25") and D(view["our_percent"]) == D("75")
    assert D(first["share"]) == D("-25000") and D(view["our_share"]) == D("-75000")
    assert D(first["balance"]) == D("-15000")  # 10,000 in against a 25,000 loss
    assert D(second["share"]) == 0 and D(second["balance"]) == D("25000")
    assert len(view["partners"]) == 2  # our own money is not listed as a partner

    # taking money out does not shrink a share
    view = give(c, ravi, "4000", "out", on="1958-01-03").json()
    assert D(view["partners"][0]["share_percent"]) == D("25")


def test_a_debt_is_a_loan_in_the_books_and_our_own_money_is_not_posted(client_as, db):
    service.ensure_chart(db)
    db.execute(text("UPDATE finance_settings SET closed_through = NULL"))
    db.commit()
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"))
    sita = terms(c, b, "Sita", "debt").json()["partners"][0]["id"]
    give(c, sita, "7000", on="1958-02-01")
    view = ours(c, b, "9000", on="1958-02-01").json()
    projector.project(db, date_from=date(1958, 2, 1), date_to=date(1958, 2, 28))
    by_amount = {D(m["amount"]): m["id"] for m in view["money"]}
    lent = entries_of(db, "demo_partner_money", by_amount[D("7000")])[-1]
    amount, zero = D("7000"), D("0")
    assert lines(db, lent) == {("1010", amount, zero), ("2400", zero, amount)}
    assert entries_of(db, "demo_partner_money", by_amount[D("9000")]) == []


def test_the_profit_report_says_how_much_is_the_partners(client_as, db):
    c, _ = client_as("owner")
    before = D(c.get("/reports/profit").json()["partners_share"])
    b = building(c, make_location(db, "Yard"), agreed_amount="1000")
    post(c, b, "payments", paid_on="1957-05-01", amount="1000", purpose="price")
    assert partner(c, b, "Gopi", "25").status_code == 201
    got = c.get("/reports/profit")
    assert got.status_code == 200, got.text
    assert D(got.json()["partners_share"]) - before == D("-250")


def test_the_books_take_out_the_partners_share(client_as, db):
    c, _ = client_as("owner")
    b = building(c, make_location(db, "Yard"), agreed_amount="100000")
    post(c, b, "payments", paid_on="1957-03-01", amount="100000", purpose="price")

    def books(**params):
        sheet = c.get("/finance/balance-sheet").json()
        pnl = c.get("/finance/profit-and-loss", params=params).json()
        return sheet, pnl

    sheet0, pnl0 = books()
    month = {"from": "1957-03-01", "to": "1957-03-31"}
    march0 = books(**month)[1]
    assert partner(c, b).status_code == 201  # 40% of a 1,00,000 loss is theirs
    sheet1, pnl1 = books()

    def moved(after, before, key):
        return D(after[key]) - D(before[key])

    assert moved(pnl1, pnl0, "net_profit") == D("40000")
    assert moved(sheet1, sheet0, "profit_so_far") == D("40000")
    assert moved(sheet1, sheet0, "total_liabilities") == D("-40000")
    assert sheet1["balanced"] is True
    assert books(**month)[1] == march0  # a chosen month shows the whole result
