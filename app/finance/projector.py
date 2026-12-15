"""
Writes the ledger from the app's own records, without touching them
(docs/FINANCE_LEDGER_DESIGN.md, section 2). Safe to run any time and as often as you like:
each record is posted once per version of that record.

  * unchanged record  -> nothing happens
  * new record        -> one entry is posted
  * changed record    -> its old entry is reversed and the new version posted
  * record that should no longer count (a cancelled sale) -> its entry is reversed

Covered: counter sales, their credit notes, billed orders and customer payments on
orders; confirmed purchases and what is paid for them; expenses; loans taken and repaid;
demolition fees and recovered goods sold without a bill; pay-outs, old-style wage
payments and staff advances; machine purchases and repairs.

Rules (section 4 of the plan), all dated the day the record says:
  Counter sale, paid       Dr cash or bank/UPI            Cr Sales (and GST payable)
  Counter sale, not paid   Dr customers owe us            Cr Sales
  Goods returned           Dr Sales (and GST payable)     Cr cash or bank/UPI (refunded)
                           store credit: Cr customers owe us (what they still owed),
                           the rest Cr customer advances (credit held for them)
  Order advance received   Dr cash or bank/UPI            Cr customer advances
  Order billed             Dr customer advances (what was received before the bill)
                           Dr customers owe us (the rest)  Cr Sales
  Payment after billing    Dr cash or bank/UPI            Cr customers owe us
  Purchase confirmed       Dr raw material bought         Cr we owe suppliers
  Purchase marked paid     Dr we owe suppliers            Cr unmatched payments
  Expense (not voided)     Dr the category's account      Cr cash or bank/UPI
  Clearing fee received    Dr cash or bank/UPI            Cr demolition income
  Recovered goods sold     Dr unmatched payments          Cr demolition income (and GST payable)
                           (no bill, so no record of how it was paid)
  Money from a partner     Dr cash or bank/UPI            Cr partners' money
  Money to a partner       Dr partners' money             Cr cash or bank/UPI
  Money borrowed           Dr cash or bank/UPI            Cr loans to repay
  Loan paid back           Dr loans to repay              Cr cash or bank/UPI
                           (its interest is an expense, posted as one)
  Pay-out to staff         Dr wages (gross)               Cr cash or bank/UPI (net paid)
                                                             and staff advances (taken back)
  Old-style wage payment   Dr wages                       Cr cash
  Staff advance given      Dr staff advances              Cr cash
  Advance paid back        Dr cash                        Cr staff advances
  Machine bought           Dr machines (at cost)          Cr unmatched payments
  Machine repair/service   Dr repairs and maintenance     Cr unmatched payments
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Callable, Dict, List, Optional, Tuple
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Date, cast, text
from sqlalchemy.orm import Session, selectinload

from app.finance import service
from app.finance.models import FinanceEntry
from app.finance.schemas import ReverseIn
from app.models.daily_wage import DailyWage
from app.models.demolition import (
    DemoBuilding,
    DemoPartner,
    DemoPartnerMoney,
    DemoPayment,
    DemoRecovered,
)
from app.models.expense import Expense
from app.models.loan import Loan, LoanRepayment
from app.models.machine import Machine, MachineMaintenance
from app.models.order import Order
from app.models.order_payment import OrderPayment
from app.models.payroll import PayrollPayment, WorkerAdvance
from app.models.purchase import Purchase, SupplierPayment
from app.models.sale import Sale
from app.models.sale_return import SaleReturn
from app.services.profit_service import IST_AHEAD, india_today

ZERO = Decimal("0.00")
CASH, BANK, CLEARING = "1000", "1010", "1090"
OWED_BY_CUSTOMERS, ADVANCES, SALES, GST = "1100", "2100", "4000", "2300"
STAFF_ADVANCES, MACHINES, OWED_TO_SUPPLIERS = "1300", "1400", "2000"
PURCHASES, WAGES, REPAIRS = "5000", "5100", "5200"
LOANS = "2400"
PARTNERS = "2500"
DEMOLITION_INCOME = "4100"
OTHER_COSTS, UNSORTED = "5400", "5900"
AGAIN = "#"  # marks the fingerprint of a version posted once more
LOCK_KEY = 7420011  # keeps two runs from posting the same record at once

BANK_METHODS = {
    "upi",
    "card",
    "bank",
    "cheque",
    "online",
    "netbanking",
    "neft",
    "imps",
    "razorpay",
}


@dataclass
class Plan:
    source_type: str
    source_id: str
    entry_date: date
    memo: str
    lines: List[dict]
    fingerprint: str
    exceptions: List[str] = field(default_factory=list)
    # a record stamped after midnight in India: the fingerprint it had when the ledger
    # still posted it on the day of its UTC stamp
    utc_day_fingerprint: Optional[str] = None


@dataclass
class Problem:
    source_type: str
    source_id: str
    code: str
    detail: str


@dataclass
class RunResult:
    posted: int = 0
    reversed: int = 0
    unchanged: int = 0
    nothing_to_post: int = 0
    problems: List[Problem] = field(default_factory=list)
    dry_run: bool = False


def _utc_naive(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _bill_day(created_at: datetime) -> date:
    """The day in India a bill was made; its stamp is UTC."""
    return (_utc_naive(created_at) + IST_AHEAD).date()


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(ZERO)


def _fingerprint(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:32]


def method_account(method: Optional[str]) -> Tuple[str, Optional[str]]:
    """The account money paid by this method lands in, and a problem code if unclear."""
    m = (method or "").strip().lower()
    if m == "cash":
        return CASH, None
    if m in BANK_METHODS:
        return BANK, None
    # unknown or missing: held in clearing until a person says where it went
    return CLEARING, "payment_method_unclear"


# --------------------------------------------------------------------------- plans
def _paid_by(sale: Sale, when: datetime) -> Decimal:
    """What the customer had paid on the bill by then."""
    if not sale.payments:  # an old bill, or one made from an order
        return _money(sale.amount_paid)
    stamp = _utc_naive(when)
    return sum(
        (
            _money(p.amount)
            for p in sale.live_payments
            if _utc_naive(p.created_at) <= stamp
        ),
        ZERO,
    )


def store_credit_applied(sale: Sale) -> Dict[str, Decimal]:
    """How much of each store-credit return settled what the customer still owed on the
    bill, in the order they were made. The rest is credit held for them. Later payments
    do not change it, so a return stays posted as it was."""
    total = _money(sale.total_amount)
    given = ZERO
    applied: Dict[str, Decimal] = {}
    credit = [r for r in sale.returns if r.refund_method == "store_credit"]
    for back in sorted(credit, key=lambda r: (_utc_naive(r.created_at), str(r.id))):
        owed = max(total - _paid_by(sale, back.created_at) - given, ZERO)
        applied[str(back.id)] = min(_money(back.refund_amount), owed)
        given += _money(back.refund_amount)
    return applied


def plan_sale(sale: Sale, order: Optional[Order], deposits: Decimal) -> Optional[Plan]:
    """The entry a sale should have, or None when it should not be in the books."""
    if (sale.order_status or "completed") == "cancelled":
        return None
    total = _money(sale.total_amount)
    tax = _money(sale.tax_total)
    if total <= 0:
        return None
    net = total - tax
    when = _bill_day(sale.created_at)
    exceptions: List[str] = []
    customer = str(sale.customer_id) if sale.customer_id else None

    debits: List[dict] = []
    if sale.order_type == "order":
        if order is None:
            exceptions.append("order_missing")
        use = min(deposits, total) if order is not None else ZERO
        if use > 0:
            debits.append(
                {
                    "account": ADVANCES,
                    "debit": use,
                    "party_type": "customer",
                    "party_id": customer,
                }
            )
        if total - use > 0:
            debits.append(
                {
                    "account": OWED_BY_CUSTOMERS,
                    "debit": total - use,
                    "party_type": "customer",
                    "party_id": customer,
                }
            )
    else:
        status = sale.payment_status or "pending"
        if status == "paid":
            account, problem = method_account(sale.payment_method)
            if problem:
                exceptions.append(problem)
            # store credit settled part of it: that part was never paid in money
            credit = sum(store_credit_applied(sale).values(), ZERO)
            if total - credit > 0:
                debits.append({"account": account, "debit": total - credit})
            if credit > 0:
                debits.append(
                    {
                        "account": OWED_BY_CUSTOMERS,
                        "debit": credit,
                        "party_type": "customer",
                        "party_id": customer,
                    }
                )
        else:
            if status == "partial":
                exceptions.append("partial_sale_amount_unknown")
            debits.append(
                {
                    "account": OWED_BY_CUSTOMERS,
                    "debit": total,
                    "party_type": "customer",
                    "party_id": customer,
                }
            )
    credits: List[dict] = []
    if net > 0:
        credits.append({"account": SALES, "credit": net})
    if tax > 0:
        credits.append({"account": GST, "credit": tax})

    lines = debits + credits
    for ln in lines:
        ln["location_id"] = sale.location_id
    parts = [
        str(sale.id),
        total,
        tax,
        sale.order_status,
        sale.payment_status,
        sale.payment_method,
        str(sale.created_at),
        str(sale.location_id),
        sale.order_type,
        str(order.id) if order else None,
        [d["debit"] for d in debits],
        [x["account"] for x in lines],
    ]
    # the day is part of the fingerprint only where it differs from the stamp's, so
    # that daytime bills are not all posted again
    moved = when != _utc_naive(sale.created_at).date()
    return Plan(
        source_type="sale",
        source_id=str(sale.id),
        entry_date=when,
        memo=f"Sale {sale.invoice_number or sale.id}",
        lines=lines,
        fingerprint=_fingerprint(*parts, str(when)) if moved else _fingerprint(*parts),
        utc_day_fingerprint=_fingerprint(*parts) if moved else None,
        exceptions=exceptions,
    )


def plan_sale_return(back: SaleReturn, sale: Sale) -> Optional[Plan]:
    """A credit note takes its share back out of sales and GST, on its own day. The bill
    stays as posted; a cancelled bill takes its credit notes out with it."""
    total = _money(back.refund_amount)
    if (sale.order_status or "completed") == "cancelled" or total <= 0:
        return None
    tax = sum(
        (_money(r.cgst_amount + r.sgst_amount + r.igst_amount) for r in back.items),
        ZERO,
    )
    problem = None
    settled = ZERO
    lines: List[dict] = []
    if total > tax:
        lines.append({"account": SALES, "debit": total - tax})
    if tax > 0:
        lines.append({"account": GST, "debit": tax})
    if back.refund_method == "store_credit":  # nothing left the till
        customer = {
            "party_type": "customer",
            "party_id": str(sale.customer_id) if sale.customer_id else None,
        }
        settled = store_credit_applied(sale).get(str(back.id), ZERO)
        if settled > 0:  # they owe us less
            lines.append({"account": OWED_BY_CUSTOMERS, "credit": settled, **customer})
        if total - settled > 0:  # more than they owed: we hold it for them
            lines.append({"account": ADVANCES, "credit": total - settled, **customer})
    else:
        account, problem = method_account(back.refund_method)
        lines.append({"account": account, "credit": total})
    for ln in lines:
        ln["location_id"] = sale.location_id
    return Plan(
        source_type="sale_return",
        source_id=str(back.id),
        entry_date=_bill_day(back.created_at),
        memo=f"Credit note {back.credit_note_number}",
        lines=lines,
        fingerprint=_fingerprint(
            str(back.id),
            total,
            tax,
            back.refund_method,
            str(_utc_naive(back.created_at)),
            str(sale.location_id),
            str(sale.customer_id),
            settled,
        ),
        exceptions=[problem] if problem else [],
    )


def plan_order_payment(
    payment: OrderPayment, order: Order, sale: Optional[Sale]
) -> Optional[Plan]:
    amount = _money(payment.amount)
    if amount <= 0 or payment.voided_at is not None:
        return None
    account, problem = method_account(payment.method)
    # Money received before the order was billed is held for it (a customer advance);
    # money received after is the customer paying what they owe on the bill.
    before_bill = sale is None or _utc_naive(payment.created_at) <= _utc_naive(
        sale.created_at
    )
    other = ADVANCES if before_bill else OWED_BY_CUSTOMERS
    customer = str(order.customer_id) if order.customer_id else None
    return Plan(
        source_type="order_payment",
        source_id=str(payment.id),
        entry_date=payment.paid_on,
        memo=(
            f"{'Advance' if before_bill else 'Payment'} on order {order.order_number}"
            + (f" ({payment.reference})" if payment.reference else "")
        ),
        lines=[
            {"account": account, "debit": amount},
            {
                "account": other,
                "credit": amount,
                "party_type": "customer",
                "party_id": customer,
            },
        ],
        fingerprint=_fingerprint(
            str(payment.id),
            amount,
            payment.method,
            str(payment.paid_on),
            str(order.id),
            before_bill,
        ),
        exceptions=[problem] if problem else [],
    )


def _day(stamp: datetime) -> date:
    """The day in India of a purchase or a wage payment; its stamp is UTC. A date that
    was picked arrives as midnight or noon, so it stays the day that was picked."""
    return (_utc_naive(stamp) + IST_AHEAD).date()


def _dated(stamp: datetime, fingerprint: Callable[[date], str]) -> dict:
    """The date and fingerprints of a plan dated by a UTC stamp. Only a record whose
    Indian day differs from its stamp's gets a new fingerprint."""
    when, utc_day = _day(stamp), _utc_naive(stamp).date()
    return {
        "entry_date": when,
        "fingerprint": fingerprint(when),
        "utc_day_fingerprint": fingerprint(utc_day) if when != utc_day else None,
    }


def plan_purchase(purchase: Purchase) -> Optional[Plan]:
    total = _money(purchase.total_amount)
    if purchase.status != "confirmed" or total <= 0:
        return None
    supplier = str(purchase.supplier_id) if purchase.supplier_id else None
    return Plan(
        source_type="purchase",
        source_id=str(purchase.id),
        **_dated(
            purchase.purchase_date or purchase.created_at,
            lambda day: _fingerprint(str(purchase.id), total, str(day), supplier),
        ),
        memo=f"Purchase {purchase.invoice_number or purchase.id}",
        lines=[
            {"account": PURCHASES, "debit": total},
            {
                "account": OWED_TO_SUPPLIERS,
                "credit": total,
                "party_type": "supplier",
                "party_id": supplier,
            },
        ],
    )


def plan_purchase_payment(purchase: Purchase) -> Optional[Plan]:
    """A purchase only marked paid, with no payment entered, is settled on the purchase
    date out of unmatched payments, and flagged. Entered payments post on their own."""
    total = _money(purchase.total_amount)
    if purchase.status != "confirmed" or total <= 0 or purchase.payments:
        return None
    status = purchase.payment_status or "pending"
    if status not in ("paid", "partial"):
        return None
    stamp = purchase.purchase_date or purchase.created_at
    memo = f"Paid for purchase {purchase.invoice_number or purchase.id}"
    if status == "partial":  # how much was paid is not recorded
        return Plan(
            "purchase_payment",
            str(purchase.id),
            _day(stamp),
            memo,
            [],
            "",
            ["partial_purchase_amount_unknown"],
        )
    supplier = str(purchase.supplier_id) if purchase.supplier_id else None
    return Plan(
        source_type="purchase_payment",
        source_id=str(purchase.id),
        **_dated(
            stamp,
            lambda day: _fingerprint(
                str(purchase.id), total, str(day), supplier, "paid"
            ),
        ),
        memo=memo,
        lines=[
            {
                "account": OWED_TO_SUPPLIERS,
                "debit": total,
                "party_type": "supplier",
                "party_id": supplier,
            },
            {"account": CLEARING, "credit": total},
        ],
        exceptions=["supplier_payment_unrecorded"],
    )


def plan_supplier_payment(row: SupplierPayment, purchase: Purchase) -> Optional[Plan]:
    amount = _money(row.amount)
    if row.voided_at is not None or amount <= 0:
        return None
    account, problem = method_account(row.method)
    supplier = str(purchase.supplier_id) if purchase.supplier_id else None
    memo = f"Paid for purchase {purchase.invoice_number or purchase.id}"
    return Plan(
        source_type="supplier_payment",
        source_id=str(row.id),
        entry_date=row.paid_on,
        memo=memo,
        lines=[
            {
                "account": OWED_TO_SUPPLIERS,
                "debit": amount,
                "party_type": "supplier",
                "party_id": supplier,
            },
            {"account": account, "credit": amount},
        ],
        fingerprint=_fingerprint(
            str(row.id), amount, str(row.paid_on), row.method, supplier
        ),
        exceptions=[problem] if problem else [],
    )


def expense_account(category: Optional[str]) -> str:
    c = (category or "").strip().lower()
    if any(k in c for k in ("repair", "maint", "servic")):
        return REPAIRS
    if c in ("", "other", "others", "misc", "miscellaneous"):
        return UNSORTED
    return OTHER_COSTS


def plan_expense(expense: Expense) -> Optional[Plan]:
    amount = _money(expense.amount)
    if expense.voided_at is not None or amount <= 0:
        return None
    account, problem = method_account(expense.method)
    return Plan(
        source_type="expense",
        source_id=str(expense.id),
        entry_date=expense.spent_on,
        memo=f"{expense.category}" + (f" - {expense.payee}" if expense.payee else ""),
        lines=[
            {"account": expense_account(expense.category), "debit": amount},
            {"account": account, "credit": amount},
        ],
        fingerprint=_fingerprint(
            str(expense.id),
            amount,
            str(expense.spent_on),
            expense.category,
            expense.method,
        ),
        exceptions=[problem] if problem else [],
    )


def _plan_loan_money(
    source_type: str, row, day: date, amount: Decimal, memo: str, borrowed: bool
) -> Optional[Plan]:
    if row.voided_at is not None or amount <= 0:
        return None
    account, problem = method_account(row.method)
    debit, credit = (account, LOANS) if borrowed else (LOANS, account)
    return Plan(
        source_type=source_type,
        source_id=str(row.id),
        entry_date=day,
        memo=memo,
        lines=[
            {"account": debit, "debit": amount},
            {"account": credit, "credit": amount},
        ],
        fingerprint=_fingerprint(str(row.id), amount, str(day), row.method, memo),
        exceptions=[problem] if problem else [],
    )


def plan_loan(loan: Loan) -> Optional[Plan]:
    return _plan_loan_money(
        "loan",
        loan,
        loan.taken_on,
        _money(loan.amount),
        f"Borrowed from {loan.lender_name}",
        borrowed=True,
    )


def plan_loan_repayment(row: LoanRepayment, loan: Loan) -> Optional[Plan]:
    return _plan_loan_money(
        "loan_repayment",
        row,
        row.paid_on,
        _money(row.principal),
        f"Paid back to {loan.lender_name}",
        borrowed=False,
    )


def plan_demo_fee(pay: DemoPayment, building: DemoBuilding) -> Optional[Plan]:
    """A fee the other party paid us for clearing their building. A price we pay, a
    deposit and its refund are not income."""
    amount = _money(pay.amount)
    if (
        pay.voided_at is not None
        or amount <= 0
        or pay.purpose != "price"
        or building.direction != "they_pay"
    ):
        return None
    account, problem = method_account(pay.method)
    return Plan(
        source_type="demo_fee",
        source_id=str(pay.id),
        entry_date=pay.paid_on,
        memo=f"Clearing fee: {building.name}",
        lines=[
            {"account": account, "debit": amount},
            {"account": DEMOLITION_INCOME, "credit": amount},
        ],
        fingerprint=_fingerprint(str(pay.id), amount, str(pay.paid_on), pay.method),
        exceptions=[problem] if problem else [],
    )


def plan_demo_sale(
    item: DemoRecovered, building: Optional[DemoBuilding]
) -> Optional[Plan]:
    """Recovered goods sold without a bill (one sold on a counter bill is in that bill).
    The sale records no payment method, so the money waits in the clearing account."""
    amount, tax = _money(item.sold_amount), _money(item.sold_tax)
    if (
        item.state != "sold"
        or item.state_before is not None
        or item.sold_on is None
        or amount <= 0
    ):
        return None
    what = item.description or item.kind
    lines = [
        {"account": CLEARING, "debit": amount + tax},
        {"account": DEMOLITION_INCOME, "credit": amount},
    ]
    if tax > 0:
        lines.append({"account": GST, "credit": tax})
    return Plan(
        source_type="demo_sale",
        source_id=str(item.id),
        entry_date=item.sold_on,
        memo=f"Sold {what}" + (f" from {building.name}" if building else ""),
        lines=lines,
        fingerprint=_fingerprint(str(item.id), amount, tax, str(item.sold_on)),
    )


def plan_partner_money(row: DemoPartnerMoney, kind: str, who: str) -> Optional[Plan]:
    """Money a partner or lender gives or gets back is theirs: neither income nor cost.
    Our own money recorded on a building is only a record (it is not posted)."""
    amount = _money(row.amount)
    if row.voided_at is not None or amount <= 0 or kind == "ours":
        return None
    account, problem = method_account(row.method)
    came_in = row.direction == "in"
    held = LOANS if kind == "debt" else PARTNERS
    debit, credit = (account, held) if came_in else (held, account)
    if kind == "debt":
        memo = f"{'Borrowed from' if came_in else 'Paid back to'} {who}"
    else:
        memo = f"{'From' if came_in else 'To'} partner {who}"
    return Plan(
        source_type="demo_partner_money",
        source_id=str(row.id),
        entry_date=row.paid_on,
        memo=memo,
        lines=[
            {"account": debit, "debit": amount},
            {"account": credit, "credit": amount},
        ],
        fingerprint=_fingerprint(
            str(row.id), amount, str(row.paid_on), row.method, memo
        ),
        exceptions=[problem] if problem else [],
    )


def plan_payout(pay: PayrollPayment) -> Optional[Plan]:
    gross = _money(pay.gross_daily) + _money(pay.gross_extras)
    net = _money(pay.net_paid)
    taken_back = gross - net
    if pay.voided_at is not None or gross <= 0:
        return None
    account, problem = method_account(pay.method)
    staff = str(pay.user_id)
    exceptions = [problem] if problem else []
    lines = [
        {"account": WAGES, "debit": gross, "party_type": "staff", "party_id": staff}
    ]
    if net > 0:
        lines.append({"account": account, "credit": net})
    if taken_back > 0:
        lines.append(
            {
                "account": STAFF_ADVANCES,
                "credit": taken_back,
                "party_type": "staff",
                "party_id": staff,
            }
        )
    if taken_back < 0:  # paid more than was earned: a person must look
        lines = []
        exceptions.append("payout_does_not_add_up")
    return Plan(
        source_type="payroll_payment",
        source_id=str(pay.id),
        entry_date=pay.paid_on,
        memo=f"Pay-out to staff {staff[:8]}",
        lines=lines,
        fingerprint=_fingerprint(
            str(pay.id), gross, net, str(pay.paid_on), pay.method, staff
        ),
        exceptions=exceptions,
    )


def plan_legacy_wage(wage: DailyWage) -> Optional[Plan]:
    """A wage paid on its own (not through a pay-out), always in cash."""
    amount = _money(wage.amount)
    if (
        wage.payment_status != "paid"
        or wage.payment_id is not None
        or wage.paid_at is None
        or amount <= 0
    ):
        return None
    return Plan(
        source_type="daily_wage",
        source_id=str(wage.id),
        **_dated(
            wage.paid_at,
            lambda day: _fingerprint(str(wage.id), amount, str(day)),
        ),
        memo="Daily wage paid",
        lines=[
            {"account": WAGES, "debit": amount},
            {"account": CASH, "credit": amount},
        ],
    )


def plan_staff_advance(adv: WorkerAdvance) -> Optional[Plan]:
    """Cash given to staff, or paid back on its own. Money taken back inside a pay-out
    is already part of that pay-out."""
    amount = abs(_money(adv.amount))
    inside_payout = adv.kind == "recovery" and adv.payment_id is not None
    if adv.voided_at is not None or amount <= 0 or inside_payout:
        return None
    staff = {"party_type": "staff", "party_id": str(adv.user_id)}
    if adv.kind == "advance":
        lines = [
            {"account": STAFF_ADVANCES, "debit": amount, **staff},
            {"account": CASH, "credit": amount},
        ]
        memo = f"Advance given to staff {str(adv.user_id)[:8]}"
    else:
        lines = [
            {"account": CASH, "debit": amount},
            {"account": STAFF_ADVANCES, "credit": amount, **staff},
        ]
        memo = f"Advance paid back by staff {str(adv.user_id)[:8]}"
    return Plan(
        source_type="staff_advance",
        source_id=str(adv.id),
        entry_date=adv.given_on,
        memo=memo,
        lines=lines,
        fingerprint=_fingerprint(
            str(adv.id), amount, adv.kind, str(adv.given_on), str(adv.payment_id)
        ),
    )


def plan_machine(machine: Machine) -> Optional[Plan]:
    cost = _money(machine.purchase_cost)
    if cost <= 0:
        return None
    memo = f"Machine {machine.tag} bought"
    if machine.purchase_date is None:  # cannot be dated, so only reported
        return Plan(
            "machine",
            str(machine.id),
            india_today(),
            memo,
            [],
            "",
            ["machine_date_missing"],
        )
    place = machine.location_id
    return Plan(
        source_type="machine",
        source_id=str(machine.id),
        entry_date=machine.purchase_date,
        memo=memo,
        lines=[
            {"account": MACHINES, "debit": cost, "location_id": place},
            {"account": CLEARING, "credit": cost, "location_id": place},
        ],
        fingerprint=_fingerprint(
            str(machine.id), cost, str(machine.purchase_date), str(place)
        ),
        exceptions=["machine_payment_unrecorded"],
    )


def plan_maintenance(
    job: MachineMaintenance, machine: Optional[Machine]
) -> Optional[Plan]:
    cost = _money(job.cost)
    if cost <= 0:
        return None
    place = machine.location_id if machine else None
    return Plan(
        source_type="machine_maintenance",
        source_id=str(job.id),
        entry_date=job.performed_on,
        memo=f"{job.kind.title()} on machine {machine.tag if machine else job.machine_id}",
        lines=[
            {"account": REPAIRS, "debit": cost, "location_id": place},
            {"account": CLEARING, "credit": cost, "location_id": place},
        ],
        fingerprint=_fingerprint(str(job.id), cost, str(job.performed_on), str(place)),
        exceptions=["machine_payment_unrecorded"],
    )


# ------------------------------------------------------------------------ the run
def _live_postings(
    session: Session, source_type: str, ids: List[str]
) -> Dict[str, FinanceEntry]:
    """Each source's current posting: the latest one that has not been reversed."""
    if not ids:
        return {}
    reversed_ids = session.query(FinanceEntry.reverses_id).filter(
        FinanceEntry.reverses_id.isnot(None)
    )
    rows = (
        session.query(FinanceEntry)
        .filter(
            FinanceEntry.kind == "posting",
            FinanceEntry.source_type == source_type,
            FinanceEntry.source_id.in_(ids),
            FinanceEntry.id.notin_(reversed_ids),
        )
        .order_by(FinanceEntry.created_at)
        .all()
    )
    return {r.source_id: r for r in rows}


def _reverse_live(
    session: Session, live: FinanceEntry, why: str, user_id: Optional[UUID]
):
    """Reverse on the original date when that month is open, else today."""
    for when in (live.entry_date, None):
        try:
            service.reverse(
                session, live.id, ReverseIn(reason=why, entry_date=when), user_id
            )
            return
        except HTTPException as e:
            if e.status_code != 400 or when is None:
                raise


def _free_fingerprint(session: Session, plan: Plan) -> str:
    """The ledger keeps every posting and allows each fingerprint once. A record that is
    back to a version posted before (and since reversed) gets a numbered one."""
    used = (
        session.query(FinanceEntry.id)
        .filter(
            FinanceEntry.kind == "posting",
            FinanceEntry.source_type == plan.source_type,
            FinanceEntry.source_id == plan.source_id,
            FinanceEntry.source_fingerprint.startswith(plan.fingerprint),
        )
        .count()
    )
    return f"{plan.fingerprint}{AGAIN}{used}" if used else plan.fingerprint


def _as_posted(live: FinanceEntry, plan: Plan, closed: Optional[date]) -> bool:
    """Whether the live posting can stay. A record posted on the day of its UTC stamp is
    posted again on its Indian day, but closed books are left as they were filed."""
    posted = live.source_fingerprint.split(AGAIN)[0]
    if posted == plan.fingerprint:
        return True
    return (
        posted == plan.utc_day_fingerprint
        and closed is not None
        and live.entry_date <= closed
    )


def _apply(
    session: Session,
    source_type: str,
    plans: Dict[str, Optional[Plan]],
    result: RunResult,
    user_id: Optional[UUID],
    dry_run: bool,
):
    live = _live_postings(session, source_type, list(plans))
    closed = service.closed_through(session)
    for source_id, plan in plans.items():
        current = live.get(source_id)
        if plan is not None and not plan.lines:  # nothing to post, only to report
            for code in plan.exceptions:
                result.problems.append(Problem(source_type, source_id, code, plan.memo))
            plan = None
        if plan is None:
            if current is None:
                result.nothing_to_post += 1
                continue
            result.reversed += 1
            if not dry_run:
                _reverse_live(session, current, "no longer counts", user_id)
            continue
        for code in plan.exceptions:
            result.problems.append(Problem(source_type, source_id, code, plan.memo))
        if current is not None and _as_posted(current, plan, closed):
            result.unchanged += 1
            continue
        if dry_run:
            result.posted += 1
            result.reversed += 1 if current is not None else 0
            continue
        try:
            if current is not None:
                _reverse_live(session, current, "record changed", user_id)
                result.reversed += 1
            service.post_entry(
                session,
                entry_date=plan.entry_date,
                memo=plan.memo,
                lines=plan.lines,
                kind="posting",
                created_by=user_id,
                source_type=plan.source_type,
                source_id=plan.source_id,
                source_fingerprint=_free_fingerprint(session, plan),
            )
            result.posted += 1
        except HTTPException as e:
            session.rollback()
            if e.status_code == 409:  # another run got there first
                result.unchanged += 1
                continue
            result.problems.append(
                Problem(source_type, source_id, "cannot_post", str(e.detail))
            )


def project(
    session: Session,
    user_id: Optional[UUID] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    dry_run: bool = False,
) -> RunResult:
    """Post (or, with dry_run, just count) everything in the window. No window = all."""
    result = RunResult(dry_run=dry_run)
    # The lock lives on its own connection: the session hands its connection back to
    # the pool on every commit or rollback, so unlocking through it could reach a
    # different connection and leave this lock held for good.
    with session.get_bind().connect() as lock_conn:
        lock_conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": LOCK_KEY})
        try:
            _sales(session, result, user_id, date_from, date_to, dry_run)
            _sale_returns(session, result, user_id, date_from, date_to, dry_run)
            _order_payments(session, result, user_id, date_from, date_to, dry_run)
            _costs(session, result, user_id, date_from, date_to, dry_run)
            _demolition_income(session, result, user_id, date_from, date_to, dry_run)
        finally:
            session.rollback()
            lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
    return result


def _window(query, column, date_from, date_to):
    day = cast(column, Date)
    if date_from:
        query = query.filter(day >= date_from)
    if date_to:
        query = query.filter(day <= date_to)
    return query


def _sales(session, result, user_id, date_from, date_to, dry_run):
    sales = (
        _window(session.query(Sale), Sale.created_at + IST_AHEAD, date_from, date_to)
        .options(selectinload(Sale.payments), selectinload(Sale.returns))
        .all()
    )
    order_sales = [s.id for s in sales if s.order_type == "order"]
    orders = {
        o.sale_id: o
        for o in session.query(Order).filter(Order.sale_id.in_(order_sales or [None]))
    }
    plans: Dict[str, Optional[Plan]] = {}
    for sale in sales:
        order = orders.get(sale.id)
        deposits = ZERO
        if order is not None:
            deposits = sum(
                (
                    _money(p.amount)
                    for p in session.query(OrderPayment).filter(
                        OrderPayment.order_id == order.id,
                        OrderPayment.voided_at.is_(None),
                    )
                    if _utc_naive(p.created_at) <= _utc_naive(sale.created_at)
                ),
                ZERO,
            )
        plans[str(sale.id)] = plan_sale(sale, order, deposits)
    _apply(session, "sale", plans, result, user_id, dry_run)


def _sale_returns(session, result, user_id, date_from, date_to, dry_run):
    query = session.query(SaleReturn, Sale).join(Sale, Sale.id == SaleReturn.sale_id)
    rows = _window(query, SaleReturn.created_at + IST_AHEAD, date_from, date_to)
    plans = {
        str(back.id): plan_sale_return(back, sale)
        for back, sale in rows.options(selectinload(SaleReturn.items))
    }
    _apply(session, "sale_return", plans, result, user_id, dry_run)


def _order_payments(session, result, user_id, date_from, date_to, dry_run):
    q = session.query(OrderPayment)
    if date_from:
        q = q.filter(OrderPayment.paid_on >= date_from)
    if date_to:
        q = q.filter(OrderPayment.paid_on <= date_to)
    payments = q.all()
    orders = {
        o.id: o
        for o in session.query(Order).filter(
            Order.id.in_({p.order_id for p in payments} or [None])
        )
    }
    sale_ids = {o.sale_id for o in orders.values() if o.sale_id}
    sales = {
        s.id: s for s in session.query(Sale).filter(Sale.id.in_(sale_ids or [None]))
    }
    plans: Dict[str, Optional[Plan]] = {}
    for payment in payments:
        order = orders[payment.order_id]
        plans[str(payment.id)] = plan_order_payment(
            payment, order, sales.get(order.sale_id)
        )
    _apply(session, "order_payment", plans, result, user_id, dry_run)


def _demolition_income(session, result, user_id, date_from, date_to, dry_run):
    fees = _window(
        session.query(DemoPayment, DemoBuilding).join(
            DemoBuilding, DemoBuilding.id == DemoPayment.building_id
        ),
        DemoPayment.paid_on,
        date_from,
        date_to,
    ).all()
    plans = {str(p.id): plan_demo_fee(p, b) for p, b in fees}
    _apply(session, "demo_fee", plans, result, user_id, dry_run)

    sold = _window(
        session.query(DemoRecovered, DemoBuilding).join(
            DemoBuilding, DemoBuilding.id == DemoRecovered.building_id
        ),
        DemoRecovered.sold_on,
        date_from,
        date_to,
    ).all()
    plans = {str(i.id): plan_demo_sale(i, b) for i, b in sold}
    _apply(session, "demo_sale", plans, result, user_id, dry_run)

    partner = _window(
        session.query(DemoPartnerMoney, DemoPartner, DemoBuilding)
        .join(DemoPartner, DemoPartner.id == DemoPartnerMoney.partner_id)
        .join(DemoBuilding, DemoBuilding.id == DemoPartnerMoney.building_id),
        DemoPartnerMoney.paid_on,
        date_from,
        date_to,
    ).all()
    plans = {
        str(m.id): plan_partner_money(m, p.kind, f"{p.name} ({b.name})")
        for m, p, b in partner
    }
    _apply(session, "demo_partner_money", plans, result, user_id, dry_run)


def _costs(session, result, user_id, date_from, date_to, dry_run):
    def run(source_type, rows, plan):
        plans = {str(r.id): plan(r) for r in rows}
        _apply(session, source_type, plans, result, user_id, dry_run)

    def rows(model, column):
        return _window(session.query(model), column, date_from, date_to).all()

    purchases = rows(Purchase, Purchase.purchase_date + IST_AHEAD)
    run("purchase", purchases, plan_purchase)
    # entering a payment also takes back the guessed one posted for the purchase flag
    paid = rows(SupplierPayment, SupplierPayment.paid_on)
    bought = {
        p.id: p
        for p in session.query(Purchase).filter(
            Purchase.id.in_({r.purchase_id for r in paid} or [None])
        )
    }
    flagged = {str(p.id): p for p in [*purchases, *bought.values()]}
    run("purchase_payment", list(flagged.values()), plan_purchase_payment)
    run(
        "supplier_payment",
        paid,
        lambda r: plan_supplier_payment(r, bought[r.purchase_id]),
    )
    run("expense", rows(Expense, Expense.spent_on), plan_expense)
    run("loan", rows(Loan, Loan.taken_on), plan_loan)
    repayments = rows(LoanRepayment, LoanRepayment.paid_on)
    loans = {
        loan.id: loan
        for loan in session.query(Loan).filter(
            Loan.id.in_({r.loan_id for r in repayments} or [None])
        )
    }
    run(
        "loan_repayment",
        repayments,
        lambda r: plan_loan_repayment(r, loans[r.loan_id]),
    )
    run("payroll_payment", rows(PayrollPayment, PayrollPayment.paid_on), plan_payout)
    # ponytail: a wage flipped back to unpaid with its paid_at cleared drops out of the
    # window and is not reversed; wages are never un-paid in the app today
    wages = _window(
        session.query(DailyWage).filter(DailyWage.payment_id.is_(None)),
        DailyWage.paid_at + IST_AHEAD,
        date_from,
        date_to,
    ).all()
    run("daily_wage", wages, plan_legacy_wage)
    run(
        "staff_advance", rows(WorkerAdvance, WorkerAdvance.given_on), plan_staff_advance
    )
    run("machine", rows(Machine, Machine.purchase_date), plan_machine)

    jobs = rows(MachineMaintenance, MachineMaintenance.performed_on)
    machines = {
        m.id: m
        for m in session.query(Machine).filter(
            Machine.id.in_({j.machine_id for j in jobs} or [None])
        )
    }
    plans = {str(j.id): plan_maintenance(j, machines.get(j.machine_id)) for j in jobs}
    _apply(session, "machine_maintenance", plans, result, user_id, dry_run)
