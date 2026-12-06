"""
Money the profit report counts as "other income" reaches the ledger too: clearing fees the
other party pays us, and recovered goods sold without a bill.

The ledger can never be emptied, so these dated records sit in 1955 and 1956, years no other
test uses.
"""

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.finance import projector, reconcile, service
from app.models.demolition import DemoBuilding, DemoPayment, DemoRecovered
from tests.test_finance_projector import entries_of, lines
from tests.test_iam import make_user
from tests.test_locations_stock import make_location

D = Decimal


@pytest.fixture(autouse=True)
def chart_and_open_books(db):
    service.ensure_chart(db)
    db.execute(text("UPDATE finance_settings SET closed_through = NULL"))
    db.commit()
    yield
    db.rollback()


def building(db, direction="they_pay"):
    b = DemoBuilding(
        code=f"DM-T{uuid.uuid4().hex[:8]}",
        name="Old school",
        client_kind="private",
        direction=direction,
        agreed_amount=D("100000"),
        place_id=make_location(db, f"Yard {uuid.uuid4().hex[:5]}").id,
        created_by=make_user(db, "owner").id,
    )
    db.add(b)
    db.commit()
    return b


def fee(db, b, amount="30000", on=date(1955, 4, 2), method="upi", purpose="price"):
    p = DemoPayment(
        building_id=b.id,
        paid_on=on,
        amount=D(amount),
        purpose=purpose,
        method=method,
        created_by=b.created_by,
    )
    db.add(p)
    db.commit()
    return p


def sold(db, b, amount="8000", tax="0", on=date(1955, 4, 5), before=None):
    r = DemoRecovered(
        building_id=b.id,
        kind="door",
        quantity=D("2"),
        unit="piece",
        state="sold",
        state_before=before,
        sold_on=on,
        sold_amount=D(amount),
        sold_tax=D(tax),
        created_by=b.created_by,
    )
    db.add(r)
    db.commit()
    return r


def post_year(db, year=1955):
    return projector.project(db, date_from=date(year, 1, 1), date_to=date(year, 12, 31))


def live(db, source_type, source_id):
    db.expire_all()
    rows = [e for e in entries_of(db, source_type, source_id) if e.kind == "posting"]
    return rows[-1] if rows else None


def test_a_clearing_fee_is_income_in_the_account_it_was_paid_to(db):
    p = fee(db, building(db))
    post_year(db)
    assert lines(db, live(db, "demo_fee", p.id)) == {
        ("1010", D("30000.00"), D("0.00")),
        ("4100", D("0.00"), D("30000.00")),
    }


def test_a_price_we_pay_a_deposit_and_a_voided_fee_are_not_income(db):
    paying = building(db, "we_pay")
    ours = building(db)
    price_we_pay = fee(db, paying)
    deposit = fee(db, ours, purpose="deposit")
    voided = fee(db, ours)
    voided.voided_at = datetime.now(timezone.utc)
    db.commit()
    post_year(db)
    for p in (price_we_pay, deposit, voided):
        assert live(db, "demo_fee", p.id) is None


def test_a_fee_voided_later_is_taken_out_again(db):
    p = fee(db, building(db))
    post_year(db)
    p.voided_at = datetime.now(timezone.utc)
    db.commit()
    post_year(db)
    db.expire_all()
    assert sorted(e.kind for e in entries_of(db, "demo_fee", p.id)) == [
        "posting",
        "reversal",
    ]


def test_recovered_goods_sold_without_a_bill_are_income_waiting_in_clearing(db):
    item = sold(db, building(db), "8000", tax="400")
    result = post_year(db)
    assert lines(db, live(db, "demo_sale", item.id)) == {
        ("1090", D("8400.00"), D("0.00")),
        ("4100", D("0.00"), D("8000.00")),
        ("2300", D("0.00"), D("400.00")),
    }
    # no payment method on the sale, so nothing for a person to fix
    assert [p for p in result.problems if p.source_id == str(item.id)] == []


def test_goods_sold_on_a_counter_bill_are_in_that_bill_not_here(db):
    item = sold(db, building(db), before="in_depot")
    post_year(db)
    assert live(db, "demo_sale", item.id) is None


def test_the_reconciliation_sees_other_income_and_agrees_once_posted(db):
    b = building(db)
    fee(db, b, "30000", on=date(1956, 4, 2))
    sold(db, b, "8000", on=date(1956, 4, 5))
    start, end = date(1956, 1, 1), date(1956, 12, 31)

    def month():
        return {m.month: m for m in reconcile.reconcile(db, start, end).months}[
            "1956-04"
        ]

    before = month()
    assert before.report_other_income == D("38000.00")
    assert before.other_income_difference == D("-38000.00")
    post_year(db, 1956)
    after = month()
    assert after.ledger_other_income == D("38000.00")
    assert after.other_income_difference == 0
