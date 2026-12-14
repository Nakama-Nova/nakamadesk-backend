"""Till sessions and the X / Z report.

A session is a window of time at one place. The report adds up what happened at that place
inside the window, straight from the bills, payments, returns and cash movements, so there is
no second set of numbers to drift: sales created in the window, payments received in the
window (on bills and on orders), refunds paid in the window. Closing stores the report as it
was (the Z-report).

ponytail: a payment taken in an earlier session and voided in this one is not netted here
(it belongs to the earlier day); a bill cancelled after its cash was taken is only flagged
(cancelled_with_payments), the refund itself is entered as a cash pay-out by the manager.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.order import Order
from app.models.order_payment import OrderPayment
from app.models.plant_unit import PlantUnit
from app.models.sale import Sale
from app.models.sale_payment import SalePayment
from app.models.sale_return import SaleReturn
from app.models.till import CashMovement, TillSession

ZERO = Decimal("0.00")


def _q(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"))


def _naive(d: datetime) -> datetime:
    """Sale.created_at has no time zone (UTC); compare like with like."""
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _window(s: TillSession):
    return s.opened_at, (s.closed_at or datetime.now(timezone.utc))


def get(db: Session, session_id: UUID) -> TillSession:
    s = db.get(TillSession, session_id)
    if not s:
        raise HTTPException(status_code=404, detail="Till session not found")
    return s


def current(db: Session, place_id: UUID) -> Optional[TillSession]:
    return (
        db.query(TillSession)
        .filter(TillSession.plant_unit_id == place_id, TillSession.status == "open")
        .first()
    )


def require_open_till(db: Session, place_id) -> None:
    """409 when this place insists on an open till (require_till) and none is open.
    A place with no till or no switch is never blocked."""
    if place_id is None:
        return
    place = db.get(PlantUnit, place_id)
    if place and place.has_till and place.require_till and not current(db, place_id):
        raise HTTPException(
            status_code=409,
            detail=f"No till is open at {place.name}. Open it before selling.",
        )


def open_till(
    db: Session, place_id: UUID, opening_float: Decimal, user_id
) -> TillSession:
    place = db.get(PlantUnit, place_id)
    if not place or not place.is_active:
        raise HTTPException(status_code=404, detail="Place not found")
    if not place.has_till:
        raise HTTPException(status_code=422, detail=f"{place.name} has no till")
    s = TillSession(
        plant_unit_id=place_id, opened_by=user_id, opening_float=_q(opening_float)
    )
    db.add(s)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"A till is already open at {place.name}. Close it first.",
        ) from None
    db.refresh(s)
    return s


def add_cash(
    db: Session, s: TillSession, kind: str, amount, reason: str, user_id
) -> CashMovement:
    if s.status != "open":
        raise HTTPException(status_code=409, detail="This till is closed")
    m = CashMovement(
        session_id=s.id,
        kind=kind,
        amount=_q(amount),
        reason=reason.strip(),
        created_by=user_id,
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    return m


def _money_in(db: Session, s: TillSession, start, end):
    """Every live payment taken at this till's place in the window, on a bill or on an
    order. A bill made from an order has no payment rows of its own (the money stays on
    the order, and the bill refuses payments), so nothing is counted twice."""
    on_bills = (
        db.query(
            SalePayment.method.label("method"),
            SalePayment.amount.label("amount"),
            Sale.order_status.label("status"),
        )
        .join(Sale, Sale.id == SalePayment.sale_id)
        .filter(
            Sale.location_id == s.plant_unit_id,
            SalePayment.created_at >= start,
            SalePayment.created_at <= end,
            SalePayment.voided_at.is_(None),
        )
    )
    on_orders = (
        db.query(OrderPayment.method, OrderPayment.amount, Order.status)
        .join(Order, Order.id == OrderPayment.order_id)
        .filter(
            OrderPayment.location_id == s.plant_unit_id,
            OrderPayment.created_at >= start,
            OrderPayment.created_at <= end,
            OrderPayment.voided_at.is_(None),
        )
    )
    return on_bills.union_all(on_orders).subquery()


def report(db: Session, s: TillSession) -> dict:
    """The figures for this session's window. Live while open; frozen into s.report at close."""
    start, end = _window(s)
    count, total, disc, tax = (
        db.query(
            func.count(Sale.id),
            func.coalesce(func.sum(Sale.total_amount), 0),
            func.coalesce(func.sum(Sale.discount), 0),
            func.coalesce(func.sum(Sale.tax_total), 0),
        )
        .filter(
            Sale.location_id == s.plant_unit_id,
            Sale.created_at >= _naive(start),
            Sale.created_at <= _naive(end),
            func.coalesce(Sale.order_status, "completed") != "cancelled",
        )
        .one()
    )

    money = _money_in(db, s, start, end)
    received = {
        m: (_q(a), n)
        for m, a, n in db.query(
            money.c.method, func.sum(money.c.amount), func.count()
        ).group_by(money.c.method)
    }
    refunded = {
        m: _q(a)
        for m, a in db.query(
            SaleReturn.refund_method, func.sum(SaleReturn.refund_amount)
        )
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .filter(
            Sale.location_id == s.plant_unit_id,
            SaleReturn.created_at >= start,
            SaleReturn.created_at <= end,
        )
        .group_by(SaleReturn.refund_method)
    }
    cancelled = (
        db.query(func.coalesce(func.sum(money.c.amount), 0))
        .filter(money.c.status == "cancelled")
        .scalar()
    )
    moves = {
        k: _q(a)
        for k, a in db.query(CashMovement.kind, func.sum(CashMovement.amount))
        .filter(CashMovement.session_id == s.id)
        .group_by(CashMovement.kind)
    }
    none = (ZERO, 0)
    by_method = [
        {
            "method": m,
            "received": received.get(m, none)[0],
            "refunded": refunded.get(m, ZERO),
            "net": received.get(m, none)[0] - refunded.get(m, ZERO),
            "count": received.get(m, none)[1],
        }
        for m in sorted(set(received) | set(refunded))
    ]
    cash_in = received.get("cash", none)[0]
    cash_out = refunded.get("cash", ZERO)
    pay_in, pay_out = moves.get("pay_in", ZERO), moves.get("pay_out", ZERO)
    float_ = _q(s.opening_float)
    return {
        "sales_count": count,
        "sales_total": _q(total),
        "discount_total": _q(disc),
        "tax_total": _q(tax),
        "by_method": by_method,
        "cash_received": cash_in,
        "cash_refunded": cash_out,
        "pay_in": pay_in,
        "pay_out": pay_out,
        "opening_float": float_,
        "expected_cash": float_ + cash_in - cash_out + pay_in - pay_out,
        "cancelled_with_payments": _q(cancelled),
    }


def _jsonable(rep: dict) -> dict:
    def conv(v):
        return str(v) if isinstance(v, Decimal) else v

    return {
        k: (
            [{kk: conv(vv) for kk, vv in row.items()} for row in v]
            if isinstance(v, list)
            else conv(v)
        )
        for k, v in rep.items()
    }


def close_till(
    db: Session, s: TillSession, counted, breakdown, note, user_id
) -> TillSession:
    if s.status != "open":
        raise HTTPException(status_code=409, detail="This till is already closed")
    s.closed_at = datetime.now(
        timezone.utc
    )  # fixes the window before the figures are read
    rep = report(db, s)
    counted = _q(counted)
    variance = counted - rep["expected_cash"]
    if variance != 0 and not (note or "").strip():
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=(
                f"The drawer is {'over' if variance > 0 else 'short'} by "
                f"{abs(variance)}. Say why in the note."
            ),
        )
    s.status, s.closed_by = "closed", user_id
    s.counted_cash, s.expected_cash, s.variance = (
        counted,
        rep["expected_cash"],
        variance,
    )
    s.count_breakdown, s.close_note = breakdown, (note or "").strip() or None
    s.report = _jsonable(rep)
    if variance < 0:
        from app.services import owner_alerts  # late: alerts read much of the system

        owner_alerts.queue(
            db,
            "till_short",
            f"Till short by Rs. {abs(variance)} at {owner_alerts.place(db, s.plant_unit_id)}",
            f"Closed by {owner_alerts.person(db, user_id)} on {owner_alerts.now_words()}.\n"
            f"Expected Rs. {rep['expected_cash']}, counted Rs. {counted}.\nNote: {s.close_note}",
        )
    db.commit()
    db.refresh(s)
    return s


def movements(db: Session, s: TillSession) -> List[CashMovement]:
    return (
        db.query(CashMovement)
        .filter(CashMovement.session_id == s.id)
        .order_by(CashMovement.created_at)
        .all()
    )
