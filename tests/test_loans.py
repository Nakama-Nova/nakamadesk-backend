"""
Money borrowed from people (relatives, friends) and paid back, and the ledger posting
itself without anyone pressing a button.

The ledger can never be emptied, so the dated records here sit in 1951, a year no other
test uses.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.core import finance_loop
from app.finance import projector, service
from app.models.expense import Expense
from app.services.profit_service import india_today
from tests.conftest import TestingSessionLocal
from tests.test_finance_projector import entries_of, lines

D = Decimal
START, END = date(1951, 1, 1), date(1951, 12, 31)


@pytest.fixture(autouse=True)
def chart_and_open_books(db):
    service.ensure_chart(db)
    db.execute(text("UPDATE finance_settings SET closed_through = NULL"))
    db.commit()
    yield
    db.rollback()


def borrow(client, amount="400000.00", method="cash", on="1951-03-01", **extra):
    body = {
        "lender_name": f"Relative {uuid.uuid4().hex[:6]}",
        "taken_on": on,
        "amount": amount,
        "method": method,
        **extra,
    }
    return client.post("/finance/loans", json=body)


def repay(client, loan_id, principal="0", interest="0", method="upi", on="1951-04-01"):
    body = {
        "paid_on": on,
        "principal": principal,
        "interest": interest,
        "method": method,
    }
    return client.post(f"/finance/loans/{loan_id}/repayments", json=body)


def post_year(db):
    return projector.project(db, date_from=START, date_to=END)


def live_entry(db, source_type, source_id):
    db.expire_all()
    posted = [e for e in entries_of(db, source_type, source_id) if e.kind == "posting"]
    return posted[-1] if posted else None


def test_a_loan_is_recorded_and_the_whole_of_it_is_owed(auth_client):
    r = borrow(auth_client, note="to buy an old building")
    assert r.status_code == 201, r.text
    loan = r.json()
    assert D(loan["amount"]) == D("400000.00")
    assert D(loan["repaid"]) == 0
    assert D(loan["owed"]) == D("400000.00")
    listed = {x["id"]: x for x in auth_client.get("/finance/loans").json()}
    assert listed[loan["id"]]["note"] == "to buy an old building"


def test_paying_back_lowers_what_is_owed_and_interest_becomes_an_expense(
    auth_client, db
):
    loan = borrow(auth_client, "100000.00").json()
    r = repay(auth_client, loan["id"], principal="25000.00", interest="1500.00")
    assert r.status_code == 201, r.text
    after = r.json()
    assert D(after["repaid"]) == D("25000.00")
    assert D(after["owed"]) == D("75000.00")
    assert D(after["interest_paid"]) == D("1500.00")
    expense = db.get(Expense, uuid.UUID(after["repayments"][0]["expense_id"]))
    assert (expense.category, expense.amount, expense.method) == (
        "Loan interest",
        D("1500.00"),
        "upi",
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"principal": "100000.01"},  # more than is owed
        {"principal": "0", "interest": "0"},  # nothing paid
        {"principal": "10", "on": "1951-02-28"},  # before the money was borrowed
        {"principal": "10", "on": str(date.today() + timedelta(days=3))},
    ],
)
def test_a_wrong_repayment_is_refused(auth_client, kwargs):
    loan = borrow(auth_client, "100000.00").json()
    assert repay(auth_client, loan["id"], **kwargs).status_code == 422


def test_a_loan_dated_in_the_future_is_refused(auth_client):
    tomorrow = str(india_today() + timedelta(days=1))
    assert borrow(auth_client, on=tomorrow).status_code == 422


def test_undoing_a_repayment_owes_it_again_and_voids_its_interest(auth_client, db):
    loan = borrow(auth_client, "100000.00").json()
    paid = repay(auth_client, loan["id"], principal="40000", interest="900").json()
    row = paid["repayments"][0]
    # the loan cannot be taken back while money has been paid against it
    assert (
        auth_client.post(
            f"/finance/loans/{loan['id']}/void", json={"reason": "typed wrong"}
        ).status_code
        == 409
    )
    r = auth_client.post(
        f"/finance/loans/repayments/{row['id']}/void", json={"reason": "typed wrong"}
    )
    assert r.status_code == 200, r.text
    assert D(r.json()["owed"]) == D("100000.00")
    assert D(r.json()["interest_paid"]) == 0
    assert db.get(Expense, uuid.UUID(row["expense_id"])).voided_at is not None
    r = auth_client.post(
        f"/finance/loans/{loan['id']}/void", json={"reason": "typed wrong"}
    )
    assert r.status_code == 200, r.text
    assert D(r.json()["owed"]) == 0
    assert loan["id"] not in {x["id"] for x in auth_client.get("/finance/loans").json()}


def test_a_manager_reads_loans_but_only_the_owner_writes_them(client_as):
    client, _ = client_as("manager")
    assert client.get("/finance/loans").status_code == 200
    assert borrow(client).status_code == 403
    client, _ = client_as("sales")
    assert client.get("/finance/loans").status_code == 403


def test_the_ledger_shows_a_loan_as_money_in_that_we_owe(auth_client, db):
    loan = borrow(auth_client, "50000.00", method="upi").json()
    paid = repay(
        auth_client, loan["id"], principal="20000.00", interest="500", method="cash"
    ).json()
    row = paid["repayments"][0]
    post_year(db)
    assert lines(db, live_entry(db, "loan", loan["id"])) == {
        ("1010", D("50000.00"), D("0.00")),
        ("2400", D("0.00"), D("50000.00")),
    }
    assert lines(db, live_entry(db, "loan_repayment", row["id"])) == {
        ("2400", D("20000.00"), D("0.00")),
        ("1000", D("0.00"), D("20000.00")),
    }
    # the interest reaches the ledger as the expense it is
    assert live_entry(db, "expense", row["expense_id"]) is not None


def test_an_undone_loan_is_reversed_in_the_ledger(auth_client, db):
    loan = borrow(auth_client, "7000.00").json()
    post_year(db)
    auth_client.post(f"/finance/loans/{loan['id']}/void", json={"reason": "twice"})
    post_year(db)
    db.expire_all()
    kinds = sorted(e.kind for e in entries_of(db, "loan", loan["id"]))
    assert kinds == ["posting", "reversal"]


def test_the_server_posts_new_records_to_the_ledger_by_itself(
    auth_client, db, monkeypatch
):
    loan = borrow(auth_client, "1234.00").json()
    monkeypatch.setattr(finance_loop, "SessionLocal", TestingSessionLocal)
    finance_loop.run_once()
    assert live_entry(db, "loan", loan["id"]) is not None


def test_a_record_changed_back_to_how_it_was_is_posted_again(db):
    """An amount typed wrong and then put back: the ledger has seen that version before."""
    row = Expense(spent_on=date(1951, 6, 1), category="Rent", amount=D("100.00"))
    db.add(row)
    db.commit()
    for amount in ("100.00", "200.00", "100.00"):
        db.get(Expense, row.id).amount = D(amount)
        db.commit()
        assert [p for p in post_year(db).problems if p.code == "cannot_post"] == []
    assert lines(db, live_entry(db, "expense", str(row.id))) == {
        ("5400", D("100.00"), D("0.00")),
        ("1000", D("0.00"), D("100.00")),
    }
    again = post_year(db)  # and it settles: nothing left to do
    assert (again.posted, again.reversed) == (0, 0)


def correct(client, loan, **change):
    keys = (
        "lender_name",
        "taken_on",
        "amount",
        "method",
        "source",
        "interest_type",
        "rate",
        "rate_basis",
        "compound_every",
        "months",
        "gold_grams",
        "reference",
        "note",
    )
    return client.put(
        f"/finance/loans/{loan['id']}", json={**{k: loan[k] for k in keys}, **change}
    )


def test_a_loan_typed_wrong_is_corrected_and_the_ledger_follows(auth_client, db):
    loan = borrow(auth_client, "50000.00").json()
    paid = repay(auth_client, loan["id"], principal="10000", interest="500").json()
    post_year(db)
    r = correct(auth_client, loan, amount="45000.00", lender_name="Right Name")
    assert r.status_code == 200, r.text
    assert D(r.json()["owed"]) == D("35000.00")
    db.expire_all()
    interest = db.get(Expense, uuid.UUID(paid["repayments"][0]["expense_id"]))
    assert interest.payee == "Right Name"
    post_year(db)
    entry = live_entry(db, "loan", loan["id"])
    assert entry.memo == "Borrowed from Right Name"
    assert lines(db, entry) == {
        ("1000", D("45000.00"), D("0.00")),
        ("2400", D("0.00"), D("45000.00")),
    }


def test_a_correction_cannot_contradict_what_was_paid_back(auth_client, client_as):
    loan = borrow(auth_client, "50000.00").json()
    repay(auth_client, loan["id"], principal="10000", on="1951-04-01")
    assert correct(auth_client, loan, amount="9999.00").status_code == 422
    assert correct(auth_client, loan, taken_on="1951-04-02").status_code == 422
    manager, _ = client_as("manager")
    assert correct(manager, loan).status_code == 403


def test_an_undone_loan_cannot_be_corrected(auth_client):
    loan = borrow(auth_client, "100.00").json()
    auth_client.post(f"/finance/loans/{loan['id']}/void", json={"reason": "twice"})
    assert correct(auth_client, loan).status_code == 409


def use(client, loan_id, amount, area="timber", on="1951-03-05", **extra):
    body = {"used_on": on, "area": area, "amount": amount, **extra}
    return client.post(f"/finance/loans/{loan_id}/uses", json=body)


def test_a_loan_shows_where_it_was_used_and_what_is_left(auth_client):
    loan = borrow(auth_client, "100000.00").json()
    assert (D(loan["used"]), D(loan["unused"])) == (0, D("100000.00"))
    use(auth_client, loan["id"], "30000", "demolition", note="old house")
    use(auth_client, loan["id"], "20000", "timber")
    r = use(auth_client, loan["id"], "5000", "demolition")
    assert r.status_code == 201, r.text
    after = r.json()
    assert (D(after["used"]), D(after["unused"])) == (D("55000"), D("45000"))
    assert {k: D(v) for k, v in after["used_by_area"].items()} == {
        "demolition": D("35000"),
        "timber": D("20000"),
    }
    assert after["uses"][0]["note"] == "old house"
    assert D(after["owed"]) == D("100000.00")  # using it does not pay it back


@pytest.mark.parametrize(
    "kwargs",
    [
        {"amount": "1000.01"},  # more than the loan
        {"amount": "0"},
        {"amount": "10", "area": "holiday"},
        {"amount": "10", "on": "1951-02-28"},  # before the money was borrowed
        {"amount": "10", "on": str(date.today() + timedelta(days=3))},
    ],
)
def test_a_wrong_use_is_refused(auth_client, kwargs):
    loan = borrow(auth_client, "1000.00").json()
    assert use(auth_client, loan["id"], **kwargs).status_code == 422


def test_an_undone_use_frees_the_money(auth_client):
    loan = borrow(auth_client, "1000.00").json()
    row = use(auth_client, loan["id"], "1000", "carving").json()["uses"][0]
    assert use(auth_client, loan["id"], "1").status_code == 422  # all used
    url = f"/finance/loans/uses/{row['id']}/void"
    r = auth_client.post(url, json={"reason": "wrong area"})
    assert r.status_code == 200, r.text
    assert (D(r.json()["unused"]), r.json()["uses"]) == (D("1000"), [])
    assert auth_client.post(url, json={"reason": "again"}).status_code == 409


def test_a_use_posts_nothing_to_the_books(auth_client, db):
    loan = borrow(auth_client, "1000.00").json()
    post_year(db)
    before = db.query(Expense).count()
    use(auth_client, loan["id"], "400", "furniture")
    assert db.query(Expense).count() == before
    again = post_year(db)
    assert (again.posted, again.reversed) == (0, 0)


def test_a_correction_cannot_contradict_how_the_loan_was_used(auth_client):
    loan = borrow(auth_client, "1000.00").json()
    use(auth_client, loan["id"], "600", on="1951-03-05")
    assert correct(auth_client, loan, amount="599.00").status_code == 422
    assert correct(auth_client, loan, taken_on="1951-03-06").status_code == 422
    assert correct(auth_client, loan, amount="600.00").status_code == 200


def test_a_voided_loan_counts_no_use(auth_client):
    loan = borrow(auth_client, "1000.00").json()
    use(auth_client, loan["id"], "600")
    r = auth_client.post(f"/finance/loans/{loan['id']}/void", json={"reason": "twice"})
    assert r.status_code == 200, r.text
    assert (D(r.json()["used"]), D(r.json()["unused"])) == (0, 0)
    assert r.json()["used_by_area"] == {}
    assert use(auth_client, loan["id"], "1").status_code == 409


def test_only_the_owner_says_where_a_loan_went(auth_client, client_as):
    loan = borrow(auth_client, "1000.00").json()
    manager, _ = client_as("manager")
    assert use(manager, loan["id"], "10").status_code == 403
