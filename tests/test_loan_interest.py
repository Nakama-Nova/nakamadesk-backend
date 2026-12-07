"""
Interest on borrowed money: simple or compound, quoted as rupees per 100 a month or as
percent a year, over the months the money is held.

Dated records sit in 1952, which no other test uses.
"""

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.finance import service

D = Decimal


@pytest.fixture(autouse=True)
def chart(db):
    service.ensure_chart(db)


def borrow(client, **extra):
    body = {
        "lender_name": f"Lender {uuid.uuid4().hex[:6]}",
        "taken_on": "1952-01-01",
        "amount": "100000.00",
        "method": "cash",
        "interest_type": "simple",
        "rate": "2",
        "rate_basis": "per_100_month",
        **extra,
    }
    return client.post("/finance/loans", json=body)


def at(client, loan_id, day):
    rows = client.get("/finance/loans", params={"as_of": day}).json()
    return next(x for x in rows if x["id"] == loan_id)


def repay(client, loan_id, on, principal="0", interest="0"):
    r = client.post(
        f"/finance/loans/{loan_id}/repayments",
        json={"paid_on": on, "principal": principal, "interest": interest},
    )
    assert r.status_code == 201, r.text


@pytest.mark.parametrize(
    "terms, day, interest",
    [
        # 2 rupees per 100 a month, six months
        ({}, "1952-07-01", "12000.00"),
        # and half a month more: days count as thirtieths of a month
        ({}, "1952-07-16", "13000.00"),
        # 12 percent a year, ten months
        ({"rate": "12", "rate_basis": "percent_year"}, "1952-11-01", "10000.00"),
        # compound, added to the loan every year: 24,000 then 24% of 1,24,000
        ({"interest_type": "compound"}, "1954-01-01", "53760.00"),
        # compound every month, three months
        ({"interest_type": "compound", "compound_every": 1}, "1952-04-01", "6120.80"),
        # no interest
        ({"interest_type": "none", "rate": "0"}, "1954-01-01", "0.00"),
        # before the money was borrowed there is nothing
        ({}, "1951-12-01", "0.00"),
    ],
)
def test_interest_due_on_a_day(auth_client, terms, day, interest):
    r = borrow(auth_client, **terms)
    assert r.status_code == 201, r.text
    row = at(auth_client, r.json()["id"], day)
    assert D(row["interest_due"]) == D(interest)
    assert D(row["total_due"]) == D("100000.00") + D(interest)


def test_paying_interest_and_part_of_the_principal(auth_client):
    loan = borrow(auth_client).json()
    repay(auth_client, loan["id"], "1952-04-01", principal="50000", interest="6000")
    row = at(auth_client, loan["id"], "1952-07-01")
    # three more months on the half still owed
    assert (D(row["owed"]), D(row["interest_due"]), D(row["total_due"])) == (
        D("50000.00"),
        D("3000.00"),
        D("53000.00"),
    )
    assert D(row["interest_paid"]) == D("6000.00")


def test_compound_interest_paid_on_the_day_is_not_added_to_the_loan(auth_client):
    loan = borrow(auth_client, interest_type="compound").json()
    repay(auth_client, loan["id"], "1953-01-01", interest="24000")
    assert D(at(auth_client, loan["id"], "1954-01-01")["interest_due"]) == D("24000")


def test_the_months_the_money_is_held_give_a_due_day_and_what_it_will_cost(
    auth_client,
):
    loan = borrow(auth_client, months=8).json()
    assert loan["due_on"] == "1952-09-01"
    assert D(loan["interest_for_term"]) == D("16000.00")
    assert D(loan["total_for_term"]) == D("116000.00")
    assert D(loan["interest_a_month"]) == D("2000.00")
    open_ended = borrow(auth_client).json()
    assert open_ended["due_on"] is None and open_ended["interest_for_term"] is None


def test_a_gold_loan_keeps_what_was_pledged(auth_client):
    loan = borrow(
        auth_client, source="gold", gold_grams="48.250", reference="Pledge 1182"
    ).json()
    assert (loan["source"], D(loan["gold_grams"]), loan["reference"]) == (
        "gold",
        D("48.250"),
        "Pledge 1182",
    )


@pytest.mark.parametrize(
    "terms",
    [
        {"rate": "0"},  # interest chosen but no rate
        {"interest_type": "none"},  # a rate with no interest
        {"months": 0},
        {"source": "lottery"},
        {"compound_every": 5},
    ],
)
def test_wrong_terms_are_refused(auth_client, terms):
    assert borrow(auth_client, **terms).status_code == 422


def test_what_a_loan_would_cost_can_be_asked_before_taking_it(auth_client):
    r = auth_client.post(
        "/finance/loans/quote",
        json={
            "amount": "500000",
            "interest_type": "simple",
            "rate": "1.5",
            "rate_basis": "per_100_month",
            "months": 10,
        },
    )
    assert r.status_code == 200, r.text
    q = r.json()
    assert (D(q["interest_a_month"]), D(q["interest"]), D(q["total"])) == (
        D("7500.00"),
        D("75000.00"),
        D("575000.00"),
    )


def test_a_month_that_ends_early_still_counts_as_a_month():
    from app.services import loan_interest

    assert loan_interest.months_held(date(1952, 1, 31), date(1952, 2, 29)) == 1
