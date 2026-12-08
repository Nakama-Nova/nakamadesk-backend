"""
Questions the plain totals cannot answer: is this period better than the one before, which
products earn, which customers matter or have gone quiet, and what will run out first.

Money is before tax, after the bill's discount, less credit notes dated in the period.
Cancelled bills are left out. Days are days in India.
"""

from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.models.customer import Customer
from app.models.item import Item
from app.models.sale import Sale
from app.models.sale_item import SaleItem
from app.models.sale_return import SaleReturn, SaleReturnItem
from app.repositories.base import AbstractUnitOfWork
from app.services import analytics_service, reservation_service
from app.services.analytics_service import _counted, _dated
from app.services.profit_service import IST_AHEAD, india_today

ZERO = Decimal("0")


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _pct(part: Decimal, whole: Decimal) -> Optional[Decimal]:
    return _q(part / whole * 100) if whole > 0 else None


# ---- this period against the one before ---------------------------------------------


def _figures(uow, start: date, end: date) -> dict:
    sales = analytics_service.get_sales_analytics(uow, start, end)
    orders = sales.total_orders
    return {
        "revenue": _q(sales.total_revenue),
        "orders": orders,
        "average_bill": _q(sales.total_revenue / orders) if orders else _q(0),
        "discount": _q(sales.total_discount),
    }


def compare(uow: AbstractUnitOfWork, start: Optional[date], end: Optional[date]):
    """The period (this month so far, unless given) against the same number of days just
    before it. Revenue is what /reports/sales shows."""
    end = end or india_today()
    start = start or end.replace(day=1)
    previous_end = start - timedelta(days=1)
    previous_start = previous_end - (end - start)
    now = _figures(uow, start, end)
    before = _figures(uow, previous_start, previous_end)
    return {
        "start_date": start,
        "end_date": end,
        "previous_start": previous_start,
        "previous_end": previous_end,
        "current": now,
        "previous": before,
        "change_pct": {
            k: _pct(Decimal(now[k]) - Decimal(before[k]), Decimal(before[k]))
            for k in now
        },
    }


# ---- which products earn -------------------------------------------------------------


def product_earnings(db: Session, start: Optional[date], end: Optional[date], limit):
    """Per catalogue product: units kept by buyers, money, cost and what is left, the
    biggest earner first. Lines with no product (custom work, timber, demolition goods)
    are not here; /reports/business-lines covers those businesses.

    ponytail: cost is the product's cost today, not on the day of sale. Store the cost on
    the bill line if costs move enough to matter.
    """
    totals = (
        db.query(SaleItem.sale_id, func.sum(SaleItem.total_price).label("total"))
        .group_by(SaleItem.sale_id)
        .subquery()
    )
    discount_share = case(
        (SaleItem.discount.isnot(None), 0),  # already off this line
        else_=func.coalesce(Sale.discount, 0) / func.nullif(totals.c.total, 0),
    )
    # a bill line before tax, with its share of the bill's discount taken off
    net = (
        func.coalesce(SaleItem.total_price, 0)
        - func.coalesce(SaleItem.cgst_amount, 0)
        - func.coalesce(SaleItem.sgst_amount, 0)
        - func.coalesce(SaleItem.igst_amount, 0)
    ) * (1 - func.coalesce(discount_share, 0))
    sold = (
        db.query(SaleItem.item_id, func.sum(SaleItem.quantity), func.sum(net))
        .join(Sale, Sale.id == SaleItem.sale_id)
        .join(totals, totals.c.sale_id == Sale.id)
        .filter(_counted(), SaleItem.item_id.isnot(None))
    )
    sold = _dated(sold, Sale.created_at, start, end).group_by(SaleItem.item_id)
    per_item = {i: [int(n), Decimal(money or 0), int(n)] for i, n, money in sold}

    back = (
        db.query(
            SaleReturnItem.item_id,
            SaleReturn.restocked,
            func.sum(SaleReturnItem.quantity),
            func.sum(SaleReturnItem.taxable_value),
        )
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .filter(_counted(), SaleReturnItem.item_id.isnot(None))
    )
    back = _dated(back, SaleReturn.created_at, start, end)
    for item_id, restocked, units, money in back.group_by(
        SaleReturnItem.item_id, SaleReturn.restocked
    ):
        row = per_item.setdefault(item_id, [0, ZERO, 0])
        row[0] -= int(units)
        row[1] -= Decimal(money)
        if restocked:  # goods that did not come back to the shelf were still spent
            row[2] -= int(units)

    items = db.query(Item).filter(Item.id.in_(list(per_item))) if per_item else []
    rows = []
    for item in items:
        units, revenue, units_costed = per_item[item.id]
        unit_cost = Decimal(item.production_cost or 0) or Decimal(
            item.purchase_price or 0
        )
        cost = _q(unit_cost * units_costed) if unit_cost else None
        revenue = _q(revenue)
        earned = None if cost is None else revenue - cost
        rows.append(
            {
                "item_id": item.id,
                "name": item.name,
                "sku": item.sku,
                "quantity_sold": units,
                "revenue": revenue,
                "cost": cost,
                "earned": earned,
                "margin_pct": None if earned is None else _pct(earned, revenue),
            }
        )
    rows.sort(key=lambda r: (r["earned"] is None, -(r["earned"] or 0), r["sku"]))
    return rows[:limit]


# ---- which customers matter ----------------------------------------------------------


def _by_customer(db: Session, start: Optional[date], end: Optional[date]) -> dict:
    """{customer_id (None = walk-in): [bills, spent before tax, last bill's UTC stamp]}"""
    bills = db.query(
        Sale.customer_id,
        func.count(Sale.id),
        func.sum(
            func.coalesce(Sale.total_amount, 0) - func.coalesce(Sale.tax_total, 0)
        ),
        func.max(Sale.created_at),
    ).filter(_counted())
    bills = _dated(bills, Sale.created_at, start, end).group_by(Sale.customer_id)
    out = {c: [n, Decimal(money or 0), last] for c, n, money, last in bills}

    back = (
        db.query(Sale.customer_id, func.sum(SaleReturnItem.taxable_value))
        .select_from(SaleReturnItem)
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .filter(_counted())
    )
    back = _dated(back, SaleReturn.created_at, start, end).group_by(Sale.customer_id)
    for customer_id, money in back:
        out.setdefault(customer_id, [0, ZERO, None])[1] -= Decimal(money)
    return out


def customers(
    db: Session, start: Optional[date], end: Optional[date], quiet_days: int, limit: int
):
    """`top`: who spent most in the period. `quiet`: who has bought before but not in the
    last `quiet_days` days, the most valuable first (all time, whatever the period).
    Walk-in bills carry no name, so they are only totalled."""
    period = _by_customer(db, start, end)
    ever = _by_customer(db, None, None) if (start or end) else period
    walk_in = period.get(None, [0, ZERO, None])
    today = india_today()

    def last_day(customer_id) -> Optional[date]:
        stamp = ever.get(customer_id, [0, ZERO, None])[2]
        return (stamp + IST_AHEAD).date() if stamp else None

    def biggest(figures: dict, keep) -> list:
        ids = [c for c in figures if c is not None and keep(c)]
        ids.sort(key=lambda c: (-figures[c][1], str(c)))
        return ids[:limit]

    top = biggest(period, lambda c: True)
    quiet = biggest(
        ever,
        lambda c: ever[c][2] is not None and (today - last_day(c)).days >= quiet_days,
    )
    people = {
        c.id: c for c in db.query(Customer).filter(Customer.id.in_([*top, *quiet]))
    }

    def row(customer_id, figures) -> dict:
        bills, spent, _stamp = figures[customer_id]
        last = last_day(customer_id)
        who = people[customer_id]
        return {
            "customer_id": customer_id,
            "name": who.name,
            "phone": who.phone,
            "bills": bills,
            "spent": _q(spent),
            "last_bill_on": last,
            "days_since_last": (today - last).days if last else None,
        }

    return {
        "quiet_days": quiet_days,
        "top": [row(c, period) for c in top],
        "quiet": [row(c, ever) for c in quiet],
        "walk_in": {"bills": walk_in[0], "spent": _q(walk_in[1])},
    }


# ---- what runs out first -------------------------------------------------------------

MIN_DAYS_RATED = 7  # one sale on a product's first day is not a daily rate


def stock_cover(db: Session, window_days: int, limit: int):
    """For products sold in the last `window_days` days: how many days the free stock
    (on the shelf less what is held for orders) lasts at that rate, soonest first.
    Made-to-order and retired products are left out.

    ponytail: a flat average, blind to season and festival rushes. Weight recent weeks,
    or compare with the same weeks last year, once there are years of bills.
    """
    today = india_today()
    first = today - timedelta(days=window_days - 1)
    since = datetime.combine(first, time()) - IST_AHEAD

    sold = (
        db.query(SaleItem.item_id, func.sum(SaleItem.quantity))
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(_counted(), Sale.created_at >= since, SaleItem.item_id.isnot(None))
        .group_by(SaleItem.item_id)
    )
    units = {i: int(n) for i, n in sold}
    back = (
        db.query(SaleReturnItem.item_id, func.sum(SaleReturnItem.quantity))
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .join(SaleItem, SaleItem.id == SaleReturnItem.sale_item_id)
        .filter(
            _counted(), Sale.created_at >= since, SaleReturnItem.item_id.isnot(None)
        )
        .group_by(SaleReturnItem.item_id)
    )
    for item_id, n in back:
        units[item_id] = units.get(item_id, 0) - int(n)
    units = {i: n for i, n in units.items() if n > 0}
    if not units:
        return []

    held = reservation_service.held_by_item(db)
    items = db.query(Item).filter(
        Item.id.in_(list(units)),
        Item.is_active.isnot(False),
        Item.made_to_order.is_(False),
    )
    rows = []
    for item in items:
        on_sale = (today - (item.created_at + IST_AHEAD).date()).days + 1
        rated = max(MIN_DAYS_RATED, min(window_days, on_sale))
        free = max(0, int(item.current_stock or 0) - held.get(str(item.id), 0))
        rows.append(
            {
                "item_id": item.id,
                "name": item.name,
                "sku": item.sku,
                "free_stock": free,
                "sold_in_window": units[item.id],
                "per_day": _q(Decimal(units[item.id]) / rated),
                "days_left": free * rated // units[item.id],
            }
        )
    rows.sort(key=lambda r: (r["days_left"], r["sku"]))
    return rows[:limit]
