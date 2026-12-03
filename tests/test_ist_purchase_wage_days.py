"""
A purchase's date and the moment a wage was paid are stamped in UTC when nobody picks
them, but belong to the day in India: 19:30 UTC on 31 March is 1 April. A day somebody
did pick arrives as midnight or noon and must stay where it is.

Each test works in its own year in the 1930s, which no other test uses.
"""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.finance import projector, reconcile, service
from app.finance.schemas import ClosingIn
from app.models.attendance import Attendance
from app.models.daily_wage import DailyWage
from app.models.purchase import Purchase
from app.models.purchase_item import PurchaseItem
from app.models.raw_material import RawMaterial
from app.services import budget_service, profit_service
from tests.test_finance_costs import add, make_staff
from tests.test_finance_projector import entries_of

D = Decimal


@pytest.fixture(autouse=True)
def chart_and_open_books(db):
    service.ensure_chart(db)
    db.execute(text("UPDATE finance_settings SET closed_through = NULL"))
    db.commit()
    yield
    db.rollback()
    db.execute(text("UPDATE finance_settings SET closed_through = NULL"))
    db.commit()


def night(year):
    """19:30 UTC on 31 March = 1 a.m. on 1 April in India."""
    return datetime(year, 3, 31, 19, 30)


def days(year):
    return date(year, 3, 31), date(year, 4, 1)


def purchase(db, when, total="500", paid="paid"):
    material = add(db, RawMaterial(name=f"Teak {when.isoformat()}", unit="cft"))
    row = add(
        db,
        Purchase(
            purchase_date=when,
            total_amount=D(total),
            status="confirmed",
            payment_status=paid,
        ),
    )
    add(
        db,
        PurchaseItem(
            purchase_id=row.id,
            raw_material_id=material.id,
            quantity=1,
            unit_price=D(total),
            line_total=D(total),
        ),
    )
    return row


def wage(db, when, amount="400"):
    staff = make_staff(db)
    attendance = add(
        db,
        Attendance(
            user_id=staff.id,
            date=when.date(),
            status="present",
            daily_wage=D(amount),
            recorded_by=staff.id,
        ),
    )
    return add(
        db,
        DailyWage(
            attendance_id=attendance.id,
            amount=D(amount),
            paid_at=when,
            payment_status="paid",
        ),
    )


def sync(db, year):
    start, end = days(year)
    return projector.project(db, date_from=start, date_to=end)


def entry_dates(db, source_type, row):
    db.expire_all()
    return [(e.kind, e.entry_date) for e in entries_of(db, source_type, row.id)]


SOURCES = ("purchase", "purchase_payment", "daily_wage")


def three(db, year, when=None):
    """A paid purchase and a wage paid on its own, as (source_type, row) pairs."""
    bought = purchase(db, when or night(year))
    paid = wage(db, when or night(year))
    return list(zip(SOURCES, (bought, bought, paid), strict=True))


# ------------------------------------------------------------------ the reports


def test_the_profit_report_counts_them_on_the_indian_day(db):
    before, day = days(1930)
    three(db, 1930)

    old = profit_service.profit_report(db, before, before)
    new = profit_service.profit_report(db, day, day)

    assert (old["purchases"], old["wages"]) == (0, 0)
    assert (new["purchases"], new["wages"]) == (D(500), D(400))
    assert [m["month"] for m in new["months"]] == ["1930-04"]


def test_the_raw_material_budget_counts_it_in_the_indian_month(db):
    purchase(db, night(1931))

    assert (
        budget_service.spent(db, "raw_materials", date(1931, 3, 1), date(1931, 4, 1))
        == 0
    )
    assert budget_service.spent(
        db, "raw_materials", date(1931, 4, 1), date(1931, 5, 1)
    ) == D(500)


@pytest.mark.parametrize(
    "picked",
    [datetime(1932, 3, 31, 0, 0), datetime(1932, 3, 31, 12, 0)],
    ids=["midnight", "noon"],
)
def test_a_picked_date_does_not_move(db, picked):
    before, day = days(1932)
    row = purchase(db, picked, total="100")

    assert profit_service.profit_report(db, day, day)["purchases"] == 0
    assert budget_service.spent(db, "raw_materials", day, date(1932, 5, 1)) == 0
    sync(db, 1932)
    assert entry_dates(db, "purchase", row) == [("posting", before)]


# ------------------------------------------------------------------ the ledger


def test_the_ledger_dates_them_on_the_indian_day(db):
    before, day = days(1933)
    rows = three(db, 1933)

    assert projector.project(db, date_from=before, date_to=before).posted == 0
    assert projector.project(db, date_from=day, date_to=day).posted == 3
    for source_type, row in rows:
        assert entry_dates(db, source_type, row) == [("posting", day)]
    check = reconcile.reconcile(db, date(1933, 1, 1), date(1933, 12, 31))
    assert check.agrees


def posted_on_the_utc_day(db, year, monkeypatch):
    """As the ledger was written before: on the day of the UTC stamp."""
    with monkeypatch.context() as m:
        m.setattr(projector, "_day", lambda value: value.date())
        assert sync(db, year).posted == 3


def test_the_next_sync_moves_what_was_posted_on_the_utc_day(db, monkeypatch):
    before, day = days(1934)
    rows = three(db, 1934)
    posted_on_the_utc_day(db, 1934, monkeypatch)

    sync(db, 1934)

    for source_type, row in rows:
        assert entry_dates(db, source_type, row) == [
            ("posting", before),
            ("reversal", before),
            ("posting", day),
        ]
    assert sync(db, 1934).posted == 0  # settled


def test_closed_books_stay_where_they_were_posted(db, monkeypatch):
    before, _ = days(1935)
    rows = three(db, 1935)
    posted_on_the_utc_day(db, 1935, monkeypatch)
    service.set_closing(
        db, ClosingIn(closed_through=before, reason="month filed"), None
    )

    result = sync(db, 1935)

    assert (result.posted, result.reversed) == (0, 0)
    for source_type, row in rows:
        assert entry_dates(db, source_type, row) == [("posting", before)]


def test_a_daytime_record_is_not_posted_again(db, monkeypatch):
    rows = three(db, 1936, when=datetime(1936, 3, 31, 11, 0))
    posted_on_the_utc_day(db, 1936, monkeypatch)

    result = sync(db, 1936)

    assert (result.posted, result.reversed, result.unchanged) == (0, 0, 3)
    assert len(rows) == 3
