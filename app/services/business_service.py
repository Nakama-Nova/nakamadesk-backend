"""What each business made: the shop, the timber depot and demolition, side by side.

Money in is what was billed before tax (a bill's discount shared over its lines), less credit
notes of the period, plus demolition fees received and recovered goods sold without a bill.
Money out: for timber, the cost of the wood that was sold; for demolition, the contract price
paid, site costs and the coolies' days on its buildings; for each, the expenses marked as its
own. Raw materials, staff wages, other coolies and unmarked expenses sit with the shop.
Teak taken from a building stays demolition's, also once it is in the timber depot.
Deposits are not money made or lost, and are left out.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from sqlalchemy import Date, cast, func
from sqlalchemy.orm import Session, selectinload

from app.models.demolition import DemoBuilding, DemoCost, DemoPayment, DemoRecovered
from app.models.expense import Expense
from app.models.labour import CasualDay, CasualPayment
from app.models.sale import Sale
from app.models.sale_item import SaleItem
from app.models.sale_return import SaleReturn, SaleReturnItem
from app.models.timber import TimberLot
from app.services import profit_service

NAMES = {
    "shop": "Shop and general",
    "timber": "Timber depot",
    "demolition": "Demolition",
}
ZERO = Decimal("0")


def _q(v) -> Decimal:
    return Decimal(v or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _between(query, column, start, end):
    return profit_service._in_range(query, column, start, end)


def _building_lots(db: Session) -> set:
    """Lots of our own demolition wood, and the planks sawn from those logs."""
    recovered = db.query(DemoRecovered.timber_lot_id).filter(
        DemoRecovered.timber_lot_id.isnot(None)
    )
    sawn = db.query(TimberLot.id).filter(TimberLot.source_lot_id.in_(recovered))
    return {r[0] for r in recovered} | {r[0] for r in sawn}


def _business_of(line: SaleItem, building_lots: set) -> str:
    if line.demo_item_id or line.timber_lot_id in building_lots:
        return "demolition"
    return "timber" if line.timber_lot_id else "shop"


class _Book:
    def __init__(self):
        self.income = {k: {} for k in NAMES}
        self.costs = {k: {} for k in NAMES}

    def put(self, side: dict, business: str, label: str, amount):
        if amount:
            side[business][label] = side[business].get(label, ZERO) + Decimal(amount)


def _bills(db: Session, book: _Book, start, end):
    lots_of_buildings = _building_lots(db)
    lots = {x.id: x for x in db.query(TimberLot)}

    def wood_cost(line, pieces):
        lot = lots.get(line.timber_lot_id)
        if not lot or not lot.cost_total or not lot.received_cft:
            return ZERO
        sold = Decimal(line.timber_cft or 0) * pieces / line.quantity
        return Decimal(lot.cost_total) * sold / Decimal(lot.received_cft)

    bills = (
        db.query(Sale)
        .options(selectinload(Sale.items))
        .filter(func.coalesce(Sale.order_status, "completed") != "cancelled")
    )
    for bill in _between(bills, Sale.created_at + profit_service.IST_AHEAD, start, end):
        total = sum((Decimal(x.total_price or 0) for x in bill.items), ZERO)
        keep = 1 - (Decimal(bill.discount or 0) / total if total else ZERO)
        for line in bill.items:
            who = _business_of(line, lots_of_buildings)
            net = (
                Decimal(line.total_price or 0)
                - Decimal(line.cgst_amount or 0)
                - Decimal(line.sgst_amount or 0)
                - Decimal(line.igst_amount or 0)
            )
            book.put(book.income, who, "Billed", net * keep)
            if who == "timber":
                book.put(
                    book.costs,
                    who,
                    "Cost of timber sold",
                    wood_cost(line, line.quantity),
                )
    returned = (
        db.query(SaleReturnItem, SaleItem)
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .join(SaleItem, SaleItem.id == SaleReturnItem.sale_item_id)
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .filter(func.coalesce(Sale.order_status, "completed") != "cancelled")
    )
    day = cast(SaleReturn.created_at + profit_service.IST_AHEAD, Date)
    if start:
        returned = returned.filter(day >= start)
    if end:
        returned = returned.filter(day <= end)
    for back, line in returned:
        who = _business_of(line, lots_of_buildings)
        book.put(book.income, who, "Returns", -Decimal(back.taxable_value))
        if who == "timber" and back.sale_return.restocked:
            book.put(
                book.costs, who, "Cost of timber sold", -wood_cost(line, back.quantity)
            )


def demolition_income(db: Session, start: Optional[date], end: Optional[date]) -> list:
    """(day, label, amount) of demolition money that never passes through a bill: fees we
    are paid, and recovered goods recorded as sold without one."""
    fees = (
        db.query(DemoPayment.paid_on, DemoPayment.amount)
        .join(DemoBuilding, DemoBuilding.id == DemoPayment.building_id)
        .filter(
            DemoBuilding.direction == "they_pay",
            DemoPayment.purpose == "price",
            DemoPayment.voided_at.is_(None),
        )
    )
    sales = db.query(DemoRecovered.sold_on, DemoRecovered.sold_amount).filter(
        DemoRecovered.state == "sold",
        DemoRecovered.state_before.is_(None),  # sold on a bill: counted with the bills
    )
    out = [
        (d, "Clearing fees", a)
        for d, a in _between(fees, DemoPayment.paid_on, start, end)
    ]
    out += [
        (d, "Recovered goods sold", a)
        for d, a in _between(sales, DemoRecovered.sold_on, start, end)
    ]
    return out


def _demolition(db: Session, book: _Book, start, end):
    for _day, label, amount in demolition_income(db, start, end):
        book.put(book.income, "demolition", label, amount)
    price = (
        db.query(func.sum(DemoPayment.amount))
        .join(DemoBuilding, DemoBuilding.id == DemoPayment.building_id)
        .filter(
            DemoBuilding.direction == "we_pay",
            DemoPayment.purpose == "price",
            DemoPayment.voided_at.is_(None),
        )
    )
    book.put(
        book.costs,
        "demolition",
        "Buildings bought",
        _between(price, DemoPayment.paid_on, start, end).scalar(),
    )
    site = db.query(func.sum(DemoCost.amount)).filter(DemoCost.voided_at.is_(None))
    book.put(
        book.costs,
        "demolition",
        "Loads, machines and other",
        _between(site, DemoCost.spent_on, start, end).scalar(),
    )
    days = db.query(
        CasualDay.building_id.isnot(None), func.sum(CasualDay.amount)
    ).group_by(CasualDay.building_id.isnot(None))
    for on_building, amount in _between(days, CasualDay.work_date, start, end):
        book.put(
            book.costs,
            "demolition" if on_building else "shop",
            "Coolies (days worked)",
            amount,
        )


def _expenses(db: Session, book: _Book, start, end):
    counted = set()  # expenses already counted from their own records above
    for column in (
        DemoPayment.expense_id,
        DemoCost.expense_id,
        CasualPayment.expense_id,
    ):
        counted |= {r[0] for r in db.query(column).filter(column.isnot(None))}
    rows = db.query(Expense).filter(Expense.voided_at.is_(None))
    for e in _between(rows, Expense.spent_on, start, end):
        if e.id not in counted:
            book.put(
                book.costs, e.business or "shop", f"Expenses: {e.category}", e.amount
            )


def report(db: Session, start: Optional[date], end: Optional[date]) -> dict:
    book = _Book()
    _bills(db, book, start, end)
    _demolition(db, book, start, end)
    _expenses(db, book, start, end)
    whole = profit_service.profit_report(db, start, end)
    materials = sum(profit_service.materials_bought(db, start, end).values(), ZERO)
    book.put(book.costs, "shop", "Raw material bought", materials)
    book.put(book.costs, "shop", "Staff wages", whole["wages"])
    lines = []
    for key, name in NAMES.items():
        income = {k: _q(v) for k, v in book.income[key].items()}
        costs = {k: _q(v) for k, v in book.costs[key].items()}
        made, spent = sum(income.values(), ZERO), sum(costs.values(), ZERO)
        lines.append(
            {
                "key": key,
                "name": name,
                "income": income,
                "costs": costs,
                "income_total": _q(made),
                "cost_total": _q(spent),
                "result": _q(made - spent),
            }
        )
    return {
        "start_date": start,
        "end_date": end,
        "lines": lines,
        "result": _q(sum((x["result"] for x in lines), ZERO)),
    }
