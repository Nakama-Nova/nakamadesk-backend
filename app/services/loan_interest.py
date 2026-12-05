"""Interest on borrowed money, the way local lenders count it.

The rate is either rupees per 100 a month ("2 rupee vaddi") or percent a year. Time is
whole calendar months from the day the money was taken, and any days over count as
thirtieths of a month.

Simple interest is on the principal still owed. Compound interest adds whatever interest
is unpaid to the loan every `compound_every` months (12 = every year), and interest then
runs on that too. Money paid on a day counts before that day's compounding.
"""

import calendar
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Optional, Tuple

ZERO = Decimal(0)
CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def add_months(day: date, months: int) -> date:
    year, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + year, month + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def months_held(start: date, end: date) -> Decimal:
    if end <= start:
        return ZERO
    whole = (end.year - start.year) * 12 + end.month - start.month
    if add_months(start, whole) > end:
        whole -= 1
    days = (end - add_months(start, whole)).days
    return whole + Decimal(min(days, 30)) / 30


def monthly_rate(rate, basis: str) -> Decimal:
    """The fraction of the money charged for one month."""
    return Decimal(rate) / (100 if basis == "per_100_month" else 1200)


def position(
    loan, payments: Iterable[Tuple[date, Decimal, Decimal]], day: date
) -> Tuple[Decimal, Decimal]:
    """(principal still owed, interest due) on `day`. `loan` carries amount, taken_on,
    interest_type, rate, rate_basis and compound_every; `payments` are
    (paid_on, principal, interest). Interest due is below zero when paid in advance."""
    principal, compounded, running = Decimal(loan.amount), ZERO, ZERO
    paid = sorted(p for p in payments if p[0] <= day)
    if loan.interest_type == "none" or day < loan.taken_on:
        return principal - sum((p[1] for p in paid), ZERO), ZERO

    rate = monthly_rate(loan.rate, loan.rate_basis)
    boundaries = []
    if loan.interest_type == "compound":
        n = 1
        while (edge := add_months(loan.taken_on, n * loan.compound_every)) < day:
            boundaries.append(edge)
            n += 1

    # in date order; on one day the money paid (0) comes before the compounding (1)
    events = sorted(
        [(p[0], 0, p[1], p[2]) for p in paid]
        + [(edge, 1, ZERO, ZERO) for edge in boundaries]
        + [(day, 2, ZERO, ZERO)]
    )
    counted = ZERO  # months already charged for
    for when, kind, back, interest in events:
        months = months_held(loan.taken_on, when)
        running += (principal + compounded) * rate * (months - counted)
        counted = months
        if kind == 0:
            principal -= back
            from_compounded = min(interest, compounded)
            compounded -= from_compounded
            running -= interest - from_compounded
        elif kind == 1 and running > 0:
            compounded, running = compounded + running, ZERO
    return principal, _money(compounded + running)


def term(loan) -> Tuple[Optional[date], Optional[Decimal]]:
    """The day the money falls due and the interest if it is all held until then."""
    if not loan.months:
        return None, None
    due = add_months(loan.taken_on, loan.months)
    return due, position(loan, [], due)[1]


def a_month(loan, owed) -> Decimal:
    """One month's interest on what is owed."""
    if loan.interest_type == "none":
        return _money(0)
    return _money(Decimal(owed) * monthly_rate(loan.rate, loan.rate_basis))
