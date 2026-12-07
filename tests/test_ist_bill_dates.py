"""
Bills are stamped in UTC but belong to the day in India: one made at 19:30 UTC is a bill
of 1 a.m. the next morning. Reports, the dashboard, the ledger and the printed PDFs must
all say so, and a payment or timber entry made then without a date is dated that morning.

Ledger rows can never be deleted, so every test works in its own year in the 1940s.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from uuid import UUID

import pandas as pd
import pytest
from sqlalchemy import text

from app.finance import projector, reconcile, service
from app.finance.models import FinanceEntry
from app.finance.schemas import ClosingIn
from app.models.order_payment import OrderPayment
from app.models.sale import Sale
from app.models.sale_payment import SalePayment
from app.models.sale_return import SaleReturn, SaleReturnItem
from app.services import profit_service
from tests.test_bill_order_crud import counter_sale
from tests.test_finance_projector import make_sale
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_order_invoice import new_item
from tests.test_order_processing import new_customer, new_order, pay
from tests.test_timber import receive, setup_masters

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


def night_bill(client, h, db, year):
    item = new_item(client, h, current_stock=10, production_cost=100, gst_percent=18)
    sale = counter_sale(client, h, item, 2)
    row = db.get(Sale, UUID(sale["id"]))
    row.created_at = night(year)
    db.commit()
    return sale


def report(client, h, name, day):
    r = client.get(f"/reports/{name}?start_date={day}&end_date={day}", headers=h)
    assert r.status_code == 200, r.text
    return r


def test_the_reports_count_a_night_bill_on_the_indian_day(client, people, db):
    h = people["owner"]["h"]
    sale = night_bill(client, h, db, 1941)
    before, day = days(1941)
    total, tax = D(sale["total_amount"]), D(sale["tax_total"])

    for when, bills in ((before, 0), (day, 1)):
        sales = report(client, h, "sales", when).json()
        assert sales["total_orders"] == bills
        assert D(str(sales["total_revenue"])) == total * bills
        gst = report(client, h, "gst-summary", when).json()
        assert D(str(gst["total_tax"])) == tax * bills
        loss = report(client, h, "profit-loss", when).json()
        assert D(str(loss["total_revenue"])) == total * bills
        assert D(str(loss["total_cost"])) == D(200) * bills

    sheet = pd.read_excel(
        BytesIO(report(client, h, "export/sales", day).content), header=7
    )
    assert list(sheet["Date"]) == [str(day)]
    assert pd.read_excel(
        BytesIO(report(client, h, "export/sales", before).content), header=7
    ).empty

    listed = client.get(f"/sales/?date={day}", headers=h).json()
    assert [s["id"] for s in listed] == [sale["id"]]
    assert client.get(f"/sales/?date={before}", headers=h).json() == []


def test_a_credit_note_after_midnight_comes_off_the_indian_day(client, people, db):
    h = people["owner"]["h"]
    sale = night_bill(client, h, db, 1942)
    before, day = days(1942)
    line = db.get(Sale, UUID(sale["id"])).items[0]
    note = SaleReturn(
        credit_note_number="CN-IST-1942",
        sale_id=line.sale_id,
        reason="scratched",
        refund_method="cash",
        refund_amount=D(118),
        created_at=night(1942).replace(tzinfo=timezone.utc),
    )
    note.items.append(
        SaleReturnItem(
            sale_item_id=line.id,
            quantity=1,
            taxable_value=D(100),
            cgst_amount=D(9),
            sgst_amount=D(9),
            amount=D(118),
        )
    )
    db.add(note)
    db.commit()

    gst = report(client, h, "gst-summary", day).json()
    assert D(str(gst["total_tax"])) == D(sale["tax_total"]) - D(18)
    assert D(str(report(client, h, "sales", day).json()["total_revenue"])) == (
        D(sale["total_amount"]) - D(118)
    )
    assert D(str(report(client, h, "sales", before).json()["total_revenue"])) == 0


class _NightClock(datetime):
    """A server that keeps UTC, at 19:30 on 31 March 1943."""

    @classmethod
    def now(cls, tz=None):
        stamp = night(1943).replace(tzinfo=timezone.utc)
        return stamp.astimezone(tz) if tz else stamp.replace(tzinfo=None)


def test_the_dashboard_today_is_the_day_in_india(client, people, db, monkeypatch):
    h = people["owner"]["h"]
    sale = night_bill(client, h, db, 1943)
    monkeypatch.setattr(profit_service, "datetime", _NightClock)

    r = client.get("/dashboard/summary", headers=h)

    assert r.status_code == 200, r.text
    assert r.json()["today_sales_count"] == 1
    assert D(str(r.json()["today_revenue"])) == D(sale["total_amount"])


def entry_dates(db, sale):
    db.expire_all()
    return [
        (e.kind, e.entry_date)
        for e in db.query(FinanceEntry)
        .filter(FinanceEntry.source_id == str(sale.id))
        .order_by(FinanceEntry.created_at)
    ]


def test_the_ledger_dates_a_night_bill_on_the_indian_day(db):
    before, day = days(1944)
    sale = make_sale(db, 0, "500", when=night(1944))

    assert projector.project(db, date_from=before, date_to=before).posted == 0
    assert projector.project(db, date_from=day, date_to=day).posted == 1
    assert entry_dates(db, sale) == [("posting", day)]
    check = reconcile.reconcile(db, date(1944, 1, 1), date(1944, 12, 31))
    assert [(m.month, m.sales_difference) for m in check.months] == [("1944-04", 0)]
    assert check.agrees


def test_the_ledger_accepts_a_bill_made_after_midnight_in_india(db, monkeypatch):
    sale = make_sale(db, 0, "500", when=night(1943) - timedelta(minutes=1))
    monkeypatch.setattr(profit_service, "datetime", _NightClock)
    day = days(1943)[1]

    assert profit_service.india_today() == day
    assert service._today() == day
    projector.project(db, date_from=day, date_to=day)
    assert entry_dates(db, sale) == [("posting", day)]


def posted_on_the_utc_day(db, sale, monkeypatch):
    """As the ledger was written before: the bill on the day of its UTC stamp."""
    with monkeypatch.context() as m:
        m.setattr(projector, "_bill_day", lambda created_at: created_at.date())
        # only this test's year: the others have already been posted both ways
        start, end = days(sale.created_at.year)
        assert projector.project(db, date_from=start, date_to=end).posted == 1


def test_the_next_sync_moves_a_bill_posted_on_the_utc_day(db, monkeypatch):
    before, day = days(1945)
    sale = make_sale(db, 0, "500", when=night(1945))
    posted_on_the_utc_day(db, sale, monkeypatch)
    assert entry_dates(db, sale) == [("posting", before)]

    projector.project(db, date_from=day, date_to=day)

    assert entry_dates(db, sale) == [
        ("posting", before),
        ("reversal", before),
        ("posting", day),
    ]
    assert projector.project(db, date_from=day, date_to=day).posted == 0  # settled


def test_a_bill_in_closed_books_stays_where_it_was_posted(db, monkeypatch):
    before, day = days(1946)
    sale = make_sale(db, 0, "500", when=night(1946))
    posted_on_the_utc_day(db, sale, monkeypatch)
    service.set_closing(
        db, ClosingIn(closed_through=before, reason="month filed"), None
    )

    result = projector.project(db, date_from=day, date_to=day)

    assert (result.posted, result.reversed) == (0, 0)
    assert entry_dates(db, sale) == [("posting", before)]


@pytest.fixture
def night_clock(monkeypatch):
    """It is 19:30 UTC on 31 March 1943; returns the day it is in India."""
    monkeypatch.setattr(profit_service, "datetime", _NightClock)
    return days(1943)[1]


def test_money_taken_on_a_bill_after_midnight_is_paid_that_day(
    client, people, db, night_clock
):
    h = people["owner"]["h"]
    item = new_item(client, h, current_stock=10)
    at_the_counter = counter_sale(
        client, h, item, 1, payment_status="paid", payment_method="cash"
    )
    later = counter_sale(client, h, item, 1)
    r = client.post(
        f"/sales/{later['id']}/payments",
        headers=h,
        json={"amount": 100, "method": "upi"},
    )
    assert r.status_code == 200, r.text

    for sale in (at_the_counter, later):
        paid = client.get(f"/sales/{sale['id']}", headers=h).json()["payments"]
        assert [p["paid_on"] for p in paid] == [str(night_clock)]


def test_money_taken_on_an_order_after_midnight_is_paid_that_day(
    client, people, db, night_clock
):
    h = people["owner"]["h"]
    order = new_order(client, h, customer=new_customer(client, h), estimate=10000)

    r = pay(client, h, order, 700)

    assert r.status_code == 201, r.text
    rows = db.query(OrderPayment).filter(OrderPayment.order_id == UUID(order["id"]))
    assert night_clock in [p.paid_on for p in rows]


def test_a_payment_row_saved_without_a_day_gets_the_indian_day(
    client, people, db, night_clock
):
    h = people["owner"]["h"]
    sale = counter_sale(client, h, new_item(client, h), 1)
    order = new_order(client, h, customer=new_customer(client, h), estimate=500)
    rows = [
        SalePayment(sale_id=UUID(sale["id"]), amount=D(1)),
        OrderPayment(order_id=UUID(order["id"]), amount=D(1), method="cash"),
    ]

    db.add_all(rows)
    db.commit()

    assert [row.paid_on for row in rows] == [night_clock, night_clock]


def test_timber_booked_after_midnight_is_dated_that_day(client_as, db, night_clock):
    c, _ = client_as("owner")
    species, grade = setup_masters(c)
    lot = receive(c, species, grade, make_location(db, "Yard"))
    assert lot.status_code == 201, lot.text
    assert lot.json()["received_on"] == str(night_clock)

    r = c.post(
        f"/timber/lots/{lot.json()['id']}/seasoning", json={"state": "air_dried"}
    )

    assert r.status_code == 200, r.text
    assert r.json()["seasoning_changed_on"] == str(night_clock)


def pdf_text(client, h, url):
    r = client.get(url, headers=h)
    assert r.status_code == 200, r.text
    return r.content.decode("latin-1")


def test_the_bill_and_credit_note_pdfs_print_the_indian_day(
    client, people, db, monkeypatch
):
    from reportlab import rl_config

    monkeypatch.setattr(rl_config, "pageCompression", 0)
    h = people["owner"]["h"]
    sale = night_bill(client, h, db, 1947)
    row = db.get(Sale, UUID(sale["id"]))
    row.invoice_date = night(1947)
    note = SaleReturn(
        credit_note_number="CN-IST-1947",
        sale_id=row.id,
        reason="scratched",
        refund_method="cash",
        refund_amount=D(0),
        created_at=night(1947).replace(tzinfo=timezone.utc),
    )
    db.add(note)
    db.commit()
    before, day = days(1947)

    bill = pdf_text(client, h, f"/invoices/{sale['invoice_number']}/pdf")
    credit = pdf_text(client, h, "/returns/CN-IST-1947/pdf")

    day, before = f"{day:%d %b %Y}", f"{before:%d %b %Y}"  # as the paper writes it
    assert day in bill and before not in bill
    assert credit.count(day) >= 2  # its own date and the bill's
    assert before not in credit
