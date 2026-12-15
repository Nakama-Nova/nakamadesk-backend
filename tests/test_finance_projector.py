"""
Writing the ledger from sales and order payments: the posting rules, doing each record
once, redoing a changed record, and the check against the profit report.

Ledger rows can never be deleted, so every test works in its own year in the 1980s and
runs the projector only over that year.
"""

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.finance import projector, reconcile, service
from app.finance.models import FinanceEntry, FinanceLine
from app.models.customer import Customer
from app.models.order import Order
from app.models.order_payment import OrderPayment
from app.models.plant_unit import PlantUnit
from app.models.sale import Sale
from app.models.sale_item import SaleItem
from app.models.sale_payment import SalePayment
from app.models.sale_return import SaleReturn, SaleReturnItem
from app.services import profit_service
from app.services.profit_service import india_today

D = Decimal


def year(n):
    return 1980 + n


def window(n):
    return date(year(n), 1, 1), date(year(n), 12, 31)


def at(n, month=3, day=10, hour=11):
    return datetime(year(n), month, day, hour, 0, 0)


@pytest.fixture(autouse=True)
def chart_and_open_books(db):
    service.ensure_chart(db)
    db.execute(text("UPDATE finance_settings SET closed_through = NULL"))
    db.commit()
    yield
    db.rollback()
    db.execute(text("UPDATE finance_settings SET closed_through = NULL"))
    db.commit()


def make_sale(db, n, total, tax="0", method="cash", status="paid", when=None, **kw):
    sale = Sale(
        invoice_number=f"T-{uuid.uuid4().hex[:10]}",
        created_at=when or at(n),
        total_amount=D(total),
        tax_total=D(tax),
        payment_method=method,
        payment_status=status,
        order_type=kw.pop("order_type", "in-store"),
        order_status=kw.pop("order_status", "completed"),
        **kw,
    )
    db.add(sale)
    db.commit()
    db.refresh(sale)
    return sale


def make_order(db, sale=None):
    customer = Customer(
        name="Meena", phone="9" + "".join(str(uuid.uuid4().int % 10) for _ in range(9))
    )
    db.add(customer)
    db.flush()
    order = Order(
        order_number=f"ORD-{uuid.uuid4().hex[:8]}",
        customer_id=customer.id,
        status="confirmed",
        sale_id=sale.id if sale else None,
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


def pay(db, order, amount, method, paid_on, created):
    p = OrderPayment(
        order_id=order.id,
        amount=D(amount),
        method=method,
        paid_on=paid_on,
        created_at=created.replace(tzinfo=timezone.utc),
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def run(db, n, **kw):
    start, end = window(n)
    return projector.project(db, date_from=start, date_to=end, **kw)


def net(db, code, n):
    """What the year's entries did to one account (in its normal direction)."""
    start, end = window(n)
    led = service.ledger(db, code, start, end)
    return led.closing_balance - led.opening_balance


def entries_of(db, source_type, source_id):
    return (
        db.query(FinanceEntry)
        .filter(
            FinanceEntry.source_type == source_type,
            FinanceEntry.source_id == str(source_id),
        )
        .order_by(FinanceEntry.created_at)
        .all()
    )


def lines(db, entry):
    out = service.to_out(db, entry)
    return {(ln.account, ln.debit, ln.credit) for ln in out.lines}


# ===================================================================== counter sales
def test_a_paid_cash_sale_is_cash_in_and_sales_with_the_tax_split_off(db):
    unit = PlantUnit(
        name=f"Shop {uuid.uuid4().hex[:6]}",
        code=f"S{uuid.uuid4().hex[:6]}".upper(),
        latitude=1,
        longitude=1,
        radius_m=10,
        kind="shop",
    )
    db.add(unit)
    db.commit()
    sale = make_sale(db, 1, "1180", tax="180", location_id=unit.id)
    result = run(db, 1)
    assert (result.posted, result.reversed, result.problems) == (1, 0, [])
    [entry] = entries_of(db, "sale", sale.id)
    assert entry.kind == "posting" and entry.entry_date == date(year(1), 3, 10)
    assert lines(db, entry) == {
        ("1000", D("1180"), D("0")),
        ("4000", D("0"), D("1000")),
        ("2300", D("0"), D("180")),
    }
    assert {ln.location_id for ln in service.to_out(db, entry).lines} == {unit.id}
    assert entry.memo == f"Sale {sale.invoice_number}" and entry.source_fingerprint


@pytest.mark.parametrize(
    "method,account,problem",
    [
        ("cash", "1000", None),
        ("CASH", "1000", None),
        ("upi", "1010", None),
        ("card", "1010", None),
        ("bank", "1010", None),
        ("cheque", "1010", None),
        ("barter", "1090", "payment_method_unclear"),
        (None, "1090", "payment_method_unclear"),
        ("", "1090", "payment_method_unclear"),
    ],
)
def test_where_the_money_lands_depends_on_how_it_was_paid(db, method, account, problem):
    sale = make_sale(db, 2, "500", method=method)
    result = run(db, 2)
    [entry] = entries_of(db, "sale", sale.id)
    assert lines(db, entry) == {(account, D("500"), D("0")), ("4000", D("0"), D("500"))}
    mine = [p.code for p in result.problems if p.source_id == str(sale.id)]
    assert mine == ([problem] if problem else [])


def test_an_unpaid_sale_is_owed_by_the_customer_and_a_part_paid_one_is_flagged(db):
    pending = make_sale(db, 3, "700", status="pending", method=None)
    partial = make_sale(db, 3, "900", status="partial", method="cash", when=at(3, 4, 1))
    result = run(db, 3)
    for sale, total in ((pending, "700"), (partial, "900")):
        [entry] = entries_of(db, "sale", sale.id)
        assert lines(db, entry) == {
            ("1100", D(total), D("0")),
            ("4000", D("0"), D(total)),
        }
    assert [(p.code, p.source_id) for p in result.problems] == [
        ("partial_sale_amount_unknown", str(partial.id))
    ]
    assert net(db, "1100", 3) == D("1600") and net(db, "4000", 3) == D("1600")


def test_cancelled_and_empty_sales_are_not_posted(db):
    cancelled = make_sale(db, 4, "400", order_status="cancelled")
    zero = make_sale(db, 4, "0")
    result = run(db, 4)
    assert result.posted == 0 and result.nothing_to_post == 2
    assert (
        entries_of(db, "sale", cancelled.id) == []
        and entries_of(db, "sale", zero.id) == []
    )


# ============================================================ once, and again if changed
def test_running_twice_posts_each_record_once(db):
    sale = make_sale(db, 5, "250")
    first, second = run(db, 5), run(db, 5)
    assert (first.posted, second.posted, second.unchanged) == (1, 0, 1)
    assert len(entries_of(db, "sale", sale.id)) == 1
    assert net(db, "4000", 5) == D("250")


def test_a_changed_sale_is_reversed_and_posted_again(db):
    sale = make_sale(db, 6, "1000", method="cash")
    run(db, 6)
    sale.total_amount = D("1200")
    sale.payment_method = "upi"
    db.commit()
    result = run(db, 6)
    assert (result.posted, result.reversed) == (1, 1)
    entries = entries_of(db, "sale", sale.id)
    assert [e.kind for e in entries] == ["posting", "reversal", "posting"]
    assert net(db, "4000", 6) == D("1200")  # only the new version counts
    assert net(db, "1000", 6) == D("0") and net(db, "1010", 6) == D("1200")
    assert run(db, 6).unchanged == 1  # and it settles


def test_a_sale_cancelled_later_is_taken_out_of_the_books(db):
    sale = make_sale(db, 7, "600")
    run(db, 7)
    sale.order_status = "cancelled"
    db.commit()
    result = run(db, 7)
    assert (result.posted, result.reversed) == (0, 1)
    assert net(db, "4000", 7) == D("0") and net(db, "1000", 7) == D("0")
    assert run(db, 7).reversed == 0  # nothing left to undo


def test_only_records_in_the_window_are_touched(db):
    early = make_sale(db, 8, "100", when=at(8, 1, 5))
    late = make_sale(db, 8, "200", when=at(8, 11, 5))
    projector.project(db, date_from=date(year(8), 1, 1), date_to=date(year(8), 6, 30))
    assert (
        len(entries_of(db, "sale", early.id)) == 1
        and entries_of(db, "sale", late.id) == []
    )
    run(db, 8)
    assert (
        len(entries_of(db, "sale", late.id)) == 1
        and len(entries_of(db, "sale", early.id)) == 1
    )


def test_a_run_never_leaves_its_lock_held(db):
    start, end = window(40)
    projector.project(db, date_from=start, date_to=end)
    projector.project(db, date_from=start, date_to=end, dry_run=True)
    held = db.execute(
        text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
            "AND objid = :k AND granted"
        ),
        {"k": projector.LOCK_KEY},
    ).scalar()
    assert held == 0


def test_a_dry_run_counts_but_writes_nothing(db):
    sale = make_sale(db, 9, "100")
    result = run(db, 9, dry_run=True)
    assert result.dry_run and result.posted == 1
    assert entries_of(db, "sale", sale.id) == []


# =============================================================================== orders
def test_an_order_advance_a_bill_and_a_later_payment_clear_out(db):
    when_bill = at(10, 5, 10)
    sale = make_sale(
        db,
        10,
        "3000",
        order_type="order",
        status="partial",
        method="cash",
        when=when_bill,
    )
    order = make_order(db, sale)
    advance = pay(db, order, "1000", "cash", date(year(10), 5, 1), at(10, 5, 1))
    later = pay(db, order, "2000", "upi", date(year(10), 5, 20), at(10, 5, 20))

    result = run(db, 10)
    assert result.posted == 3 and result.problems == []
    [e_adv] = entries_of(db, "order_payment", advance.id)
    assert lines(db, e_adv) == {
        ("1000", D("1000"), D("0")),
        ("2100", D("0"), D("1000")),
    }
    [e_sale] = entries_of(db, "sale", sale.id)
    assert lines(db, e_sale) == {
        ("2100", D("1000"), D("0")),
        ("1100", D("2000"), D("0")),
        ("4000", D("0"), D("3000")),
    }
    [e_late] = entries_of(db, "order_payment", later.id)
    assert lines(db, e_late) == {
        ("1010", D("2000"), D("0")),
        ("1100", D("0"), D("2000")),
    }
    # everything cleared: nothing held, nothing owed, 3000 of sales and of money in
    assert net(db, "2100", 10) == 0 and net(db, "1100", 10) == 0
    assert net(db, "4000", 10) == D("3000")
    assert net(db, "1000", 10) + net(db, "1010", 10) == D("3000")


def test_an_advance_on_an_order_not_yet_billed_is_held_for_it(db):
    order = make_order(db)
    p = pay(db, order, "500", "upi", date(year(11), 2, 2), at(11, 2, 2))
    run(db, 11)
    [entry] = entries_of(db, "order_payment", p.id)
    assert lines(db, entry) == {("1010", D("500"), D("0")), ("2100", D("0"), D("500"))}
    assert net(db, "2100", 11) == D("500")


def test_more_advance_than_the_bill_leaves_the_rest_held(db):
    sale = make_sale(
        db, 12, "3000", order_type="order", status="paid", when=at(12, 6, 10)
    )
    order = make_order(db, sale)
    pay(db, order, "4000", "cash", date(year(12), 6, 1), at(12, 6, 1))
    run(db, 12)
    [entry] = entries_of(db, "sale", sale.id)
    assert lines(db, entry) == {
        ("2100", D("3000"), D("0")),
        ("4000", D("0"), D("3000")),
    }
    assert net(db, "2100", 12) == D("1000")  # still owed back to the customer


def test_a_billed_order_with_no_order_record_is_flagged_and_treated_as_owed(db):
    sale = make_sale(db, 13, "800", order_type="order", status="pending")
    result = run(db, 13)
    assert [p.code for p in result.problems] == ["order_missing"]
    [entry] = entries_of(db, "sale", sale.id)
    assert lines(db, entry) == {("1100", D("800"), D("0")), ("4000", D("0"), D("800"))}


def test_a_payment_with_an_unclear_method_goes_to_clearing_and_is_flagged(db):
    order = make_order(db)
    p = pay(db, order, "300", "other", date(year(14), 2, 2), at(14, 2, 2))
    result = run(db, 14)
    assert [x.code for x in result.problems] == ["payment_method_unclear"]
    [entry] = entries_of(db, "order_payment", p.id)
    assert ("1090", D("300"), D("0")) in lines(db, entry)


# ================================================================ closed books
def test_a_record_in_a_closed_month_is_reported_not_posted(db):
    sale = make_sale(db, 15, "100", when=at(15, 2, 10))
    db.execute(
        text("UPDATE finance_settings SET closed_through = :d"),
        {"d": date(year(15), 2, 28)},
    )
    db.commit()
    result = run(db, 15)
    assert result.posted == 0 and [p.code for p in result.problems] == ["cannot_post"]
    assert entries_of(db, "sale", sale.id) == []
    db.execute(text("UPDATE finance_settings SET closed_through = NULL"))
    db.commit()
    assert run(db, 15).posted == 1


def test_changing_a_sale_in_a_closed_month_reverses_today_and_does_not_repost(db):
    sale = make_sale(db, 16, "100", when=at(16, 2, 10))
    run(db, 16)
    db.execute(
        text("UPDATE finance_settings SET closed_through = :d"),
        {"d": date(year(16), 2, 28)},
    )
    db.commit()
    sale.total_amount = D("150")
    db.commit()
    result = run(db, 16)
    # (the budget tests leave machine repairs in this same year, so look at sales only)
    assert result.reversed == 1
    assert [p.code for p in result.problems if p.source_type == "sale"] == [
        "cannot_post"
    ]
    reversal = [e for e in entries_of(db, "sale", sale.id) if e.kind == "reversal"][0]
    assert reversal.entry_date == india_today()  # the closed month was left alone


# ============================================================== the shadow-month check
def test_the_ledger_agrees_with_the_profit_report_only_once_everything_is_posted(db):
    make_sale(db, 17, "1180", tax="180", when=at(17, 1, 5))
    make_sale(db, 17, "700", status="pending", method=None, when=at(17, 1, 6))
    make_sale(db, 17, "999", order_status="cancelled", when=at(17, 1, 7))
    make_sale(db, 17, "400", method="upi", when=at(17, 2, 7))
    billed = make_sale(
        db, 17, "3000", order_type="order", status="partial", when=at(17, 2, 10)
    )
    order = make_order(db, billed)
    pay(db, order, "1000", "cash", date(year(17), 2, 1), at(17, 2, 1))
    pay(db, order, "2000", "upi", date(year(17), 3, 1), at(17, 3, 1))
    start, end = window(17)

    before = reconcile.reconcile(db, start, end)
    assert before.agrees is False and before.to_post == 6
    jan = next(m for m in before.months if m.month == f"{year(17)}-01")
    assert jan.report_sales == D("1700.00") and jan.ledger_sales == D("0.00")
    assert jan.sales_difference == D("-1700.00")

    run(db, 17)
    after = reconcile.reconcile(db, start, end)
    assert after.agrees is True and after.to_post == 0 and after.to_reverse == 0
    by_month = {m.month: m for m in after.months}
    assert by_month[f"{year(17)}-01"].report_sales == D(
        "1700.00"
    )  # 1000 + 700, tax left out
    assert by_month[f"{year(17)}-02"].report_sales == D("3400.00")
    assert all(
        m.sales_difference == 0 and m.payments_difference == 0 for m in after.months
    )
    assert by_month[f"{year(17)}-02"].order_payments == D("1000.00")
    assert by_month[f"{year(17)}-03"].ledger_order_payments == D("2000.00")

    billed.total_amount = D("3500")  # a bill changes after posting
    db.commit()
    drift = reconcile.reconcile(db, start, end)
    assert drift.agrees is False and drift.to_reverse == 1 and drift.to_post == 1
    assert next(
        m for m in drift.months if m.month == f"{year(17)}-02"
    ).sales_difference == D("-500.00")
    run(db, 17)
    assert reconcile.reconcile(db, start, end).agrees is True


# ==================================================================== routes and roles
def test_only_the_owner_runs_the_sync_the_manager_can_read_the_checks(client_as, db):
    sale = make_sale(db, 18, "321", method="mystery")
    start, end = window(18)
    body = {"date_from": start.isoformat(), "date_to": end.isoformat()}

    manager, _ = client_as("manager")
    assert manager.post("/finance/sync", json=body).status_code == 403
    assert (
        manager.get(f"/finance/reconciliation?from={start}&to={end}").status_code == 200
    )
    seen = manager.get(f"/finance/exceptions?from={start}&to={end}")
    assert seen.status_code == 200
    assert [(p["code"], p["source_id"]) for p in seen.json()] == [
        ("payment_method_unclear", str(sale.id))
    ]
    assert entries_of(db, "sale", sale.id) == []  # reading wrote nothing

    for role in ("sales", "achari", "worker"):
        other, _ = client_as(role)
        assert other.post("/finance/sync", json=body).status_code == 403
        assert other.get("/finance/reconciliation").status_code == 403
        assert other.get("/finance/exceptions").status_code == 403

    owner, boss = client_as("owner")
    out = owner.post("/finance/sync", json=body)
    assert out.status_code == 200, out.text
    assert (
        out.json()["posted"] == 1
        and out.json()["problems"][0]["code"] == "payment_method_unclear"
    )
    [entry] = entries_of(db, "sale", sale.id)
    assert entry.created_by == boss.id
    again = owner.post("/finance/sync", json=body).json()
    assert again["posted"] == 0 and again["unchanged"] == 1

    rec = owner.get(f"/finance/reconciliation?from={start}&to={end}").json()
    assert rec["agrees"] is True and rec["to_post"] == 0
    assert rec["months"][0]["report_sales"] == "321.00"


# ===================================================================== sale returns
def make_return(
    db, sale, amount, cgst="0", sgst="0", igst="0", method="cash", when=None
):
    """A credit note with one line, as sale_returns_service would write it."""
    line = SaleItem(sale_id=sale.id, quantity=10, price_at_sale=D(amount))
    db.add(line)
    db.flush()
    back = SaleReturn(
        credit_note_number=f"CN-T-{uuid.uuid4().hex[:10]}",
        sale_id=sale.id,
        reason="scratched",
        refund_method=method,
        refund_amount=D(amount),
        created_at=(when or sale.created_at).replace(tzinfo=timezone.utc),
        items=[
            SaleReturnItem(
                sale_item_id=line.id,
                quantity=1,
                taxable_value=D(amount) - D(cgst) - D(sgst) - D(igst),
                cgst_amount=D(cgst),
                sgst_amount=D(sgst),
                igst_amount=D(igst),
                amount=D(amount),
            )
        ],
    )
    db.add(back)
    db.commit()
    db.refresh(back)
    return back


def test_a_return_takes_back_its_share_of_sales_gst_and_the_cash(db):
    sale = make_sale(db, -79, "5900", tax="900")
    run(db, -79)  # the bill was in the books before anything came back
    back = make_return(db, sale, "2950", cgst="225", sgst="225")

    assert run(db, -79).posted == 1
    [entry] = entries_of(db, "sale_return", back.id)
    assert entry.entry_date == date(year(-79), 3, 10)
    assert lines(db, entry) == {
        ("4000", D("2500.00"), D("0.00")),
        ("2300", D("450.00"), D("0.00")),
        ("1000", D("0.00"), D("2950.00")),
    }
    assert net(db, "4000", -79) == D("2500.00")
    assert net(db, "2300", -79) == D("450.00")
    assert net(db, "1000", -79) == D("2950.00")

    again = run(db, -79)
    assert again.posted == 0 and again.reversed == 0
    assert len(entries_of(db, "sale", sale.id)) == 1


@pytest.mark.parametrize(
    "n,method,account,problem",
    [
        (-78, "upi", "1010", None),
        (-77, "cheque", "1010", None),
        (-76, "store_credit", "2100", None),
        (-75, "barter", "1090", "payment_method_unclear"),
    ],
)
def test_the_refund_method_says_where_the_money_came_from(
    db, n, method, account, problem
):
    order = make_order(db)  # for a real customer to hold the credit for
    sale = make_sale(db, n, "1180", tax="180", customer_id=order.customer_id)
    back = make_return(db, sale, "590", igst="90", method=method)

    result = run(db, n)
    [entry] = entries_of(db, "sale_return", back.id)
    assert lines(db, entry) == {
        ("4000", D("500.00"), D("0.00")),
        ("2300", D("90.00"), D("0.00")),
        (account, D("0.00"), D("590.00")),
    }
    assert [p.code for p in result.problems] == ([problem] if problem else [])
    if method == "store_credit":  # money is held for them, none left the till
        held = db.query(FinanceLine).filter(
            FinanceLine.entry_id == entry.id, FinanceLine.credit > 0
        )
        assert [(x.party_type, x.party_id) for x in held] == [
            ("customer", str(order.customer_id))
        ]


def test_the_return_of_a_bill_cancelled_later_is_taken_out_too(db):
    sale = make_sale(db, -74, "1000")
    back = make_return(db, sale, "400")
    run(db, -74)

    sale.order_status = "cancelled"
    db.commit()
    assert run(db, -74).reversed == 2
    assert [e.kind for e in entries_of(db, "sale_return", back.id)] == [
        "posting",
        "reversal",
    ]
    assert net(db, "4000", -74) == 0 and net(db, "1000", -74) == 0


def test_a_return_in_a_closed_month_is_reported_not_posted(db):
    sale = make_sale(db, -73, "1000", when=at(-73, 1, 5))
    run(db, -73)
    back = make_return(db, sale, "400", when=at(-73, 1, 20))
    db.execute(
        text("UPDATE finance_settings SET closed_through = :d"),
        {"d": date(year(-73), 1, 31)},
    )
    db.commit()

    result = run(db, -73)
    assert result.posted == 0
    assert [(p.source_type, p.code) for p in result.problems] == [
        ("sale_return", "cannot_post")
    ]
    assert entries_of(db, "sale_return", back.id) == []


def test_a_return_counts_on_its_own_day_in_india_in_books_and_reports(db):
    sale = make_sale(db, -72, "1180", tax="180", when=at(-72, 1, 10))
    # 8 pm UTC on 31 January is 1 February in India
    back = make_return(db, sale, "590", cgst="45", sgst="45", when=at(-72, 1, 31, 20))
    cancelled = make_sale(db, -72, "700", order_status="cancelled", when=at(-72, 1, 11))
    make_return(db, cancelled, "700", when=at(-72, 2, 2))

    report = profit_service.profit_report(db, *window(-72))
    assert [(m["month"], m["sales"]) for m in report["months"]] == [
        (f"{year(-72)}-01", D("1000.00")),
        (f"{year(-72)}-02", D("-500.00")),
    ]
    assert report["sales"] == D("500.00") and report["profit"] == D("500.00")
    # a period with the credit note but not the bill
    later = profit_service.profit_report(db, date(year(-72), 2, 1), window(-72)[1])
    assert later["sales"] == D("-500.00")

    run(db, -72)
    [entry] = entries_of(db, "sale_return", back.id)
    assert entry.entry_date == date(year(-72), 2, 1)
    after = reconcile.reconcile(db, *window(-72))
    assert after.agrees is True


def test_a_return_taken_at_the_counter_reaches_the_books_and_the_report(
    auth_client, db
):
    today = india_today()
    item = auth_client.post(
        "/items/",
        json={
            "sku": f"RT-{uuid.uuid4().hex[:8]}",
            "name": "Chair",
            "selling_price": 2500,
            "current_stock": 5,
            "gst_percent": 18,
        },
    ).json()

    def reported():
        r = auth_client.get(f"/reports/profit?start_date={today}&end_date={today}")
        return D(r.json()["sales"])

    before = reported()
    sale = auth_client.post(
        "/sales/",
        json={
            "items": [{"item_id": item["id"], "quantity": 2}],
            "payments": [{"amount": 5900, "method": "cash"}],
        },
    ).json()
    back = auth_client.post(
        f"/sales/{sale['id']}/returns",
        json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}],
            "reason": "one too many",
            "refund_method": "cash",
        },
    ).json()
    assert reported() - before == D("2500.00")

    projector.project(db, date_from=today, date_to=today)
    [entry] = entries_of(db, "sale_return", back["id"])
    assert entry.entry_date == today
    assert lines(db, entry) == {
        ("4000", D("2500.00"), D("0.00")),
        ("2300", D("450.00"), D("0.00")),
        ("1000", D("0.00"), D("2950.00")),
    }


def take_payment(db, sale, amount, method="cash", hour=13):
    """A payment row on the bill, stamped after the bill and the credit note."""
    db.add(
        SalePayment(
            sale_id=sale.id,
            amount=D(amount),
            method=method,
            paid_on=sale.created_at.date(),
            created_at=sale.created_at.replace(hour=hour, tzinfo=timezone.utc),
        )
    )
    db.commit()


def test_store_credit_on_an_unpaid_bill_comes_off_what_the_customer_owes(db):
    order = make_order(db)
    sale = make_sale(
        db, -71, "5900", tax="900", status="pending", method=None, customer_id=order.customer_id
    )  # fmt: skip
    back = make_return(db, sale, "2950", cgst="225", sgst="225", method="store_credit")
    sale.payment_status = "partial"  # what the bill shows once the credit is on it
    db.commit()

    run(db, -71)
    [entry] = entries_of(db, "sale_return", back.id)
    assert lines(db, entry) == {
        ("4000", D("2500.00"), D("0.00")),
        ("2300", D("450.00"), D("0.00")),
        ("1100", D("0.00"), D("2950.00")),  # no credit is held: they just owe less
    }
    assert net(db, "1100", -71) == D("2950.00") and net(db, "2100", -71) == 0

    # they pay the rest: cash 2,950 comes in, and nothing is owed or held
    take_payment(db, sale, "2950")
    sale.payment_status, sale.payment_method = "paid", "cash"
    db.commit()
    run(db, -71)
    assert net(db, "1000", -71) == D("2950.00")
    assert net(db, "1100", -71) == 0 and net(db, "2100", -71) == 0
    assert net(db, "4000", -71) == D("2500.00") and net(db, "2300", -71) == D("450.00")
    assert run(db, -71).posted == 0


def test_credit_beyond_what_was_owed_is_held_for_the_customer(db):
    order = make_order(db)
    sale = make_sale(db, -70, "5900", tax="900", customer_id=order.customer_id)
    take_payment(db, sale, "4000", hour=9)  # before the credit note
    sale.payment_status, sale.payment_method = "paid", "cash"
    db.commit()
    back = make_return(db, sale, "2950", cgst="225", sgst="225", method="store_credit")

    run(db, -70)
    [entry] = entries_of(db, "sale_return", back.id)
    assert lines(db, entry) == {
        ("4000", D("2500.00"), D("0.00")),
        ("2300", D("450.00"), D("0.00")),
        ("1100", D("0.00"), D("1900.00")),  # what was still owed
        ("2100", D("0.00"), D("1050.00")),  # the rest of the credit
    }
    [posted] = entries_of(db, "sale", sale.id)
    assert lines(db, posted) == {
        ("1000", D("4000.00"), D("0.00")),  # what was really received
        ("1100", D("1900.00"), D("0.00")),
        ("4000", D("0.00"), D("5000.00")),
        ("2300", D("0.00"), D("900.00")),
    }
    assert net(db, "1100", -70) == 0 and net(db, "2100", -70) == D("1050.00")
    assert net(db, "1000", -70) == D("4000.00")
