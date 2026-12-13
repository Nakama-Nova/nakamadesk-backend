"""
What the shop owes its suppliers, and the payments made against each purchase.

A purchase marked paid when it was saved, with no payment recorded, counts as settled.
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.purchase import Purchase, SupplierPayment
from app.services.profit_service import india_today

ZERO = Decimal("0.00")


def paid_total(purchase: Purchase) -> Decimal:
    return sum((p.amount for p in purchase.payments if not p.voided_at), ZERO)


def balance(purchase: Purchase) -> Decimal:
    if not purchase.payments and purchase.payment_status == "paid":
        return ZERO
    return max(Decimal(str(purchase.total_amount or 0)) - paid_total(purchase), ZERO)


def _status(purchase: Purchase) -> str:
    paid = paid_total(purchase)
    if paid >= Decimal(str(purchase.total_amount or 0)):
        return "paid"
    return "partial" if paid > 0 else "pending"


def _locked(db: Session, purchase_id: UUID) -> Purchase:
    purchase = (
        db.query(Purchase).filter(Purchase.id == purchase_id).with_for_update().first()
    )
    if not purchase:
        raise HTTPException(404, "Purchase not found")
    return purchase


def record(db: Session, purchase_id: UUID, data, user_id) -> SupplierPayment:
    purchase = _locked(db, purchase_id)
    if purchase.status != "confirmed":
        raise HTTPException(
            409, "Confirm the purchase (goods received) before paying it"
        )
    left = balance(purchase)
    if data.amount > left:
        raise HTTPException(422, f"Only {left} is still owed on this purchase")
    paid_on = data.paid_on or india_today()
    if paid_on > india_today():
        raise HTTPException(422, "The payment date cannot be in the future")
    payment = SupplierPayment(
        paid_on=paid_on,
        amount=data.amount,
        method=data.method,
        note=data.note,
        created_by=user_id,
    )
    purchase.payments.append(payment)
    purchase.payment_status = _status(purchase)
    db.commit()
    return payment


def void(db: Session, payment_id: UUID, reason: str, user_id) -> SupplierPayment:
    payment = db.get(SupplierPayment, payment_id)
    if not payment:
        raise HTTPException(404, "Payment not found")
    purchase = _locked(db, payment.purchase_id)
    db.refresh(payment)
    if payment.voided_at:
        raise HTTPException(409, "This payment is already voided")
    payment.voided_at = datetime.now(timezone.utc)
    payment.voided_by = user_id
    payment.void_reason = reason
    purchase.payment_status = _status(purchase)
    db.commit()
    return payment


def dues(db: Session) -> list:
    """Each supplier still owed money, the biggest first, with their unpaid bills oldest first."""
    rows = (
        db.query(Purchase)
        .filter(Purchase.status == "confirmed")
        .order_by(Purchase.purchase_date)
        .all()
    )
    by_supplier: dict = {}
    for p in rows:
        left = balance(p)
        if left <= 0:
            continue
        entry = by_supplier.setdefault(
            p.supplier_id,
            {
                "supplier_id": p.supplier_id,
                "supplier_name": p.supplier.name if p.supplier else "No supplier named",
                "phone": p.supplier.phone if p.supplier else None,
                "owed": ZERO,
                "bills": [],
            },
        )
        entry["owed"] += left
        entry["bills"].append(
            {
                "purchase_id": p.id,
                "invoice_number": p.invoice_number,
                "purchase_date": p.purchase_date.date() if p.purchase_date else None,
                "total": p.total_amount,
                "paid": paid_total(p),
                "balance": left,
                # marked part paid when it was saved, but the amount was never entered
                "part_paid_unrecorded": p.payment_status == "partial"
                and not p.payments,
            }
        )
    return sorted(by_supplier.values(), key=lambda e: e["owed"], reverse=True)
