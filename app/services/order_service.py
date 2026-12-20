"""
Service layer for Order Management.

Implements the core business logic for creating, retrieving, and
updating the lifecycle of customer orders. Follows the same UoW
(Unit of Work) pattern used in sales_service.py and inventory_service.py.

No inventory deduction or invoice generation occurs here — those
are Day 2 and Day 3 concerns.
"""

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import or_, text
from sqlalchemy.orm import joinedload, selectinload

from app.models.customer import Customer
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.order_payment import OrderPayment
from app.models.sale import Sale
from app.repositories.base import AbstractUnitOfWork
from app.schemas.order import (
    OrderCreate,
    OrderItemsUpdate,
    OrderStatusUpdate,
    OrderUpdate,
    PaymentCreate,
)
from app.services import (
    order_email_service,
    reservation_service,
    stock_location_service,
    whatsapp_service,
)
from app.services.order_invoice_service import payment_status as invoice_status
from app.services.profit_service import india_today

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Order number generation
# ---------------------------------------------------------------------------


def _generate_order_number(uow: AbstractUnitOfWork) -> str:
    """
    The next order number, ORD-YYYY-NNNN, from a per-year counter, so a number is never
    issued twice: not after an order is deleted, nor to two orders taken at once.

    The counter row is bumped in the caller's transaction, so concurrent orders queue on
    it until commit. It also never falls behind the orders already there (those from
    before the counter, or written by an older release after a rollback).
    """
    year = india_today().year
    last_no = uow.session.execute(
        text(
            "INSERT INTO order_counters (year, last_no) "
            "SELECT :y, COALESCE(MAX(CAST(substring(order_number FROM '[0-9]+$') "
            "AS integer)), 0) + 1 FROM orders WHERE order_number ~ :pattern "
            "ON CONFLICT (year) DO UPDATE "
            "SET last_no = GREATEST(order_counters.last_no + 1, excluded.last_no) "
            "RETURNING last_no"
        ),
        {"y": year, "pattern": f"^ORD-{year}-[0-9]{{1,9}}$"},
    ).scalar_one()
    return f"ORD-{year}-{last_no:04d}"


# ---------------------------------------------------------------------------
# Core order CRUD
# ---------------------------------------------------------------------------


def create_order(
    uow: AbstractUnitOfWork,
    order_data: OrderCreate,
    created_by: UUID,
) -> Order:
    """
    Create a new customer order along with all its line items.

    Validates that the customer exists (if provided) and that
    any item_id references in line items resolve to active catalogue items.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database operations.
        order_data (OrderCreate): Validated order payload from the API.
        created_by (UUID): ID of the authenticated user creating the order.

    Returns:
        Order: The fully persisted and refreshed order object.

    Raises:
        HTTPException 404: If customer_id or an item_id does not exist.
    """
    with uow:
        # Validate customer exists (if supplied)
        if order_data.customer_id:
            customer = uow.customers.get_by_id(order_data.customer_id)
            if not customer:
                raise HTTPException(
                    status_code=404,
                    detail=f"Customer {order_data.customer_id} not found",
                )

        # Validate catalogue items in line items
        for line in order_data.items:
            if line.item_id:
                item = uow.items.get_by_id(line.item_id)
                if not item:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Item {line.item_id} not found in catalogue",
                    )

        # Generate order number
        order_number = _generate_order_number(uow)

        # Build Order record
        new_order = Order(
            order_number=order_number,
            customer_id=order_data.customer_id,
            order_type=order_data.order_type,
            status="draft",
            custom_specs=order_data.custom_specs,
            reference_image_url=order_data.reference_image_url,
            estimated_amount=order_data.estimated_amount,
            advance_paid=order_data.advance_paid,
            final_amount=0,
            expected_delivery=order_data.expected_delivery,
            created_by=created_by,
            notes=order_data.notes,
            partner_name=order_data.partner_name,
            partner_commission_pct=order_data.partner_commission_pct,
        )
        uow.session.add(new_order)
        uow.flush()  # Materialise new_order.id for FK references below

        # Build OrderItem records
        for line in order_data.items:
            order_item = OrderItem(
                order_id=new_order.id,
                item_id=line.item_id,
                item_name=line.item_name,
                quantity=line.quantity,
                unit_price=line.unit_price,
                notes=line.notes,
            )
            uow.session.add(order_item)

        uow.commit()

    uow.refresh(new_order)
    logger.info(
        "Order created: %s (ID: %s) by user %s",
        new_order.order_number,
        new_order.id,
        created_by,
    )
    return get_order(uow, new_order.id)  # Eager-load for response


def get_order(uow: AbstractUnitOfWork, order_id: UUID) -> Optional[Order]:
    """
    Retrieve a single order by ID, eagerly loading its line items.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        order_id (UUID): Unique ID of the order.

    Returns:
        Optional[Order]: The order with items loaded, or None.
    """
    return (
        uow.session.query(Order)
        .options(
            joinedload(Order.items),
            joinedload(Order.customer),
            selectinload(Order.payments),
        )
        .filter(Order.id == order_id)
        .first()
    )


def list_orders(
    uow: AbstractUnitOfWork,
    limit: int = 50,
    offset: int = 0,
    status: Optional[str] = None,
    customer_id: Optional[UUID] = None,
    order_type: Optional[str] = None,
    source: Optional[str] = None,
    search: Optional[str] = None,
) -> List[Order]:
    """
    List orders with optional filtering and pagination.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        limit (int): Maximum records to return (1-100).
        offset (int): Records to skip.
        status (Optional[str]): Filter by lifecycle status.
        customer_id (Optional[UUID]): Filter by customer.
        order_type (Optional[str]): Filter by 'standard' or 'custom'.
        source (Optional[str]): Filter by 'pos' or 'web'.

    Returns:
        List[Order]: Matching orders with items loaded.
    """
    query = uow.session.query(Order).options(
        joinedload(Order.items),
        joinedload(Order.customer),
        selectinload(Order.payments),
    )

    if status:
        query = query.filter(Order.status == status)
    if customer_id:
        query = query.filter(Order.customer_id == customer_id)
    if order_type:
        query = query.filter(Order.order_type == order_type)
    if source:
        query = query.filter(Order.source == source)
    if search and search.strip():
        like = f"%{search.strip()}%"
        query = query.outerjoin(Customer, Order.customer_id == Customer.id).filter(
            or_(
                Order.order_number.ilike(like),
                Customer.name.ilike(like),
                Customer.phone.ilike(like),
            )
        )

    return query.order_by(Order.created_at.desc()).limit(limit).offset(offset).all()


def update_order_status(
    uow: AbstractUnitOfWork,
    order_id: UUID,
    update_data: OrderStatusUpdate,
    background: Optional[BackgroundTasks] = None,
) -> Order:
    """
    Transition an order to a new lifecycle status.

    Enforces valid forward-only transitions and records delivery
    timestamp when an order reaches 'delivered'.

    Valid transitions:
        draft -> confirmed -> in_production -> ready -> delivered
        Any -> cancelled

    Args:
        uow (AbstractUnitOfWork): Unit of Work.
        order_id (UUID): Unique ID of the order to update.
        update_data (OrderStatusUpdate): New status and optional note.

    Returns:
        Order: The updated order.

    Raises:
        HTTPException 404: If the order does not exist.
        HTTPException 400: If the transition is not permitted.
    """
    # Define allowed forward transitions
    _ALLOWED: dict = {
        "draft": {"confirmed", "cancelled"},
        "confirmed": {"in_production", "cancelled"},
        "in_production": {"ready", "cancelled"},
        "ready": {"delivered", "cancelled"},
        "delivered": set(),  # terminal
        "cancelled": set(),  # terminal
    }

    with uow:
        order = uow.session.query(Order).filter(Order.id == order_id).first()
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        if update_data.status == "cancelled" and order.sale_id:
            raise HTTPException(
                status_code=409,
                detail=f"This order has been billed ({order.invoice_number}). Cancel the bill first",
            )
        allowed = _ALLOWED.get(order.status, set())
        if update_data.status not in allowed:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot transition order from '{order.status}' "
                    f"to '{update_data.status}'. "
                    f"Allowed transitions: "
                    f"{sorted(allowed) or 'none (terminal state)'}"
                ),
            )

        order.status = update_data.status
        if update_data.status == "confirmed":
            reservation_service.set_aside(uow.session, order)
        elif update_data.status in ("cancelled", "delivered"):
            reservation_service.release(uow.session, order.id)
        if update_data.notes:
            order.notes = update_data.notes
        if update_data.status == "delivered":
            order.delivered_at = datetime.now(timezone.utc)

        uow.commit()

    uow.refresh(order)
    logger.info("Order %s transitioned to '%s'", order.order_number, order.status)
    if update_data.status == "confirmed":  # only draft -> confirmed can get here
        order_email_service.notify(background, order, "order_confirmed")
        whatsapp_service.notify(background, order, "order_confirmed")
    elif update_data.status == "ready":
        whatsapp_service.notify(background, order, "order_ready")
    return get_order(uow, order.id)


def add_payment(
    uow: AbstractUnitOfWork,
    order_id: UUID,
    data: PaymentCreate,
    user_id: UUID,
    background: Optional[BackgroundTasks] = None,
) -> Order:
    """
    Record money received against an order. Locks the order row so two people taking
    a payment at the same moment cannot both pass the balance check, and refuses more
    than is still due (when the order has an amount) or any payment on a cancelled order.
    """
    amount = Decimal(data.amount).quantize(Decimal("0.01"))
    with uow:
        order = (
            uow.session.query(Order)
            .filter(Order.id == order_id)
            .with_for_update()
            .first()
        )
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        if order.status == "cancelled":
            raise HTTPException(
                status_code=409, detail="A cancelled order cannot take payments"
            )
        paid = Decimal(order.advance_paid or 0)
        base = Decimal(
            order.final_amount
            if (order.final_amount or 0) > 0
            else order.estimated_amount or 0
        )
        if base > 0 and paid + amount > base:
            raise HTTPException(
                status_code=400,
                detail=f"That is more than the balance due (Rs {base - paid})",
            )
        if data.location_id is not None:  # the place is chosen as it is for a bill
            location_id = stock_location_service.get_location(
                uow.session, data.location_id
            ).id
        else:
            location_id = stock_location_service.default_shop_id(uow.session)
        payment_id = uuid4()
        uow.session.add(
            OrderPayment(
                id=payment_id,
                order_id=order.id,
                location_id=location_id,
                amount=amount,
                method=data.method,
                reference=data.reference,
                note=data.note,
                paid_on=data.paid_on or india_today(),
                created_by=user_id,
            )
        )
        order.advance_paid = paid + amount
        if order.sale_id:  # its bill shows what is still to pay
            sale = uow.session.get(Sale, order.sale_id)
            sale.payment_status = invoice_status(order.advance_paid, sale.total_amount)
            sale.payment_method = data.method
        uow.commit()
    logger.info("Payment of %s recorded on order %s", amount, order.order_number)
    order_email_service.notify(background, order, "payment_received", payment_id)
    whatsapp_service.notify(background, order, "payment_received", payment_id)
    return get_order(uow, order_id)


def update_order(uow: AbstractUnitOfWork, order_id: UUID, data: OrderUpdate) -> Order:
    """Edit the amounts, delivery date or notes of an order that is still open."""
    changes = data.model_dump(exclude_unset=True)
    with uow:
        order = (
            uow.session.query(Order)
            .filter(Order.id == order_id)
            .with_for_update()
            .first()
        )
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        if order.status in ("delivered", "cancelled"):
            raise HTTPException(
                status_code=409, detail=f"A {order.status} order cannot be edited"
            )
        if order.sale_id and ({"estimated_amount", "final_amount"} & set(changes)):
            raise HTTPException(
                status_code=409,
                detail=f"This order has been billed ({order.invoice_number}), so its amount cannot change",
            )
        final = changes.get("final_amount")
        if final is not None and 0 < final < Decimal(order.advance_paid or 0):
            raise HTTPException(
                status_code=400,
                detail=f"The final amount is less than the Rs {order.advance_paid} already paid",
            )
        for key, value in changes.items():
            setattr(order, key, value)
        uow.commit()
    return get_order(uow, order_id)


# ---------------------------------------------------------------------------
# Correcting the money on an order, and deleting an order that has nothing attached
# ---------------------------------------------------------------------------


def _live_payments(order: Order) -> List[OrderPayment]:
    return [p for p in order.payments if p.voided_at is None]


def _recount(uow: AbstractUnitOfWork, order: Order) -> None:
    """advance_paid is the sum of the live payments; the bill (if any) follows it."""
    order.advance_paid = sum(
        (Decimal(p.amount) for p in _live_payments(order)), Decimal("0.00")
    )
    if order.sale_id:
        sale = uow.session.get(Sale, order.sale_id)
        sale.payment_status = invoice_status(order.advance_paid, sale.total_amount)
        live = _live_payments(order)
        sale.payment_method = live[-1].method if live else None


def _locked_payment(uow: AbstractUnitOfWork, order_id: UUID, payment_id: UUID):
    order = (
        uow.session.query(Order).filter(Order.id == order_id).with_for_update().first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    payment = next((p for p in order.payments if p.id == payment_id), None)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found on this order")
    if payment.voided_at is not None:
        raise HTTPException(status_code=409, detail="This payment is already voided")
    return order, payment


def update_payment(
    uow: AbstractUnitOfWork, order_id: UUID, payment_id: UUID, data
) -> Order:
    """Correct a payment's amount, method, reference, note or date."""
    changes = data.model_dump(exclude_unset=True)
    with uow:
        order, payment = _locked_payment(uow, order_id, payment_id)
        if payment.method == "razorpay" and {"amount", "method"} & set(changes):
            raise HTTPException(
                status_code=409,
                detail="Razorpay took this money: its amount cannot be edited. "
                "If you refunded it there, void the payment.",
            )
        if "amount" in changes:
            others = sum(
                (Decimal(p.amount) for p in _live_payments(order) if p is not payment),
                Decimal("0.00"),
            )
            base = Decimal(
                order.final_amount
                if (order.final_amount or 0) > 0
                else order.estimated_amount or 0
            )
            if base > 0 and others + changes["amount"] > base:
                raise HTTPException(
                    status_code=400,
                    detail=f"That is more than the balance due (Rs {base - others})",
                )
        for key, value in changes.items():
            if value is not None:
                setattr(payment, key, value)
        _recount(uow, order)
        uow.commit()
    return get_order(uow, order_id)


def void_payment(
    uow: AbstractUnitOfWork, order_id: UUID, payment_id: UUID, reason: str, user_id
) -> Order:
    """Take a wrong payment off the order. It stays on record with the reason."""
    with uow:
        order, payment = _locked_payment(uow, order_id, payment_id)
        payment.voided_at = datetime.now(timezone.utc)
        payment.voided_by = user_id
        payment.void_reason = reason.strip()
        _recount(uow, order)
        uow.commit()
    logger.info("Payment %s voided on order %s", payment_id, order.order_number)
    return get_order(uow, order_id)


def delete_order(uow: AbstractUnitOfWork, order_id: UUID) -> None:
    """
    Remove an order that never went anywhere. Anything with money, a bill, production
    or a letter attached is kept (cancel it instead), so no record is left pointing at
    a missing order.
    """
    from app.models.letter import Letter
    from app.models.production_job import ProductionJob

    with uow:
        order = (
            uow.session.query(Order)
            .filter(Order.id == order_id)
            .with_for_update()
            .first()
        )
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        reasons = []
        if order.sale_id:
            reasons.append(f"it has been billed ({order.invoice_number})")
        if order.payments:
            reasons.append("it has payments on record")
        if uow.session.query(ProductionJob).filter(ProductionJob.order_id == order.id).first():  # fmt: skip
            reasons.append("it has production jobs")
        if uow.session.query(Letter).filter(Letter.order_id == order.id).first():
            reasons.append("it has letters")
        if reasons:
            raise HTTPException(
                status_code=409,
                detail=f"{order.order_number} cannot be deleted: "
                + ", ".join(reasons)
                + ". Cancel it instead.",
            )
        reservation_service.release(uow.session, order.id)
        uow.session.delete(order)
        uow.commit()
    logger.info("Order %s deleted", order.order_number)


def update_items(
    uow: AbstractUnitOfWork, order_id: UUID, data: OrderItemsUpdate
) -> Order:
    """
    Change the pieces on an order that is still open: change, add or remove them. The
    list sent is the order's pieces from now on. A confirmed order's stock hold is set
    again for the new pieces, so nothing stays held for a piece that was taken off.
    A piece being made (it has a live production job) cannot be taken off, and a billed order
    must have its bill cancelled first, because the bill was made from these pieces.
    """
    from app.models.production_job import ProductionJob

    with uow:
        order = (
            uow.session.query(Order)
            .filter(Order.id == order_id)
            .with_for_update()
            .first()
        )
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        if order.status in ("delivered", "cancelled"):
            raise HTTPException(
                status_code=409, detail=f"A {order.status} order cannot be edited"
            )
        if order.sale_id:
            raise HTTPException(
                status_code=409,
                detail=f"This order has been billed ({order.invoice_number}). "
                "Cancel the bill first, then change the pieces",
            )

        sent_ids = [line.id for line in data.items if line.id]
        if len(sent_ids) != len(set(sent_ids)):
            raise HTTPException(
                status_code=422, detail="A piece is listed more than once"
            )
        on_order = {line.id: line for line in order.items}
        for line_id in sent_ids:
            if line_id not in on_order:
                raise HTTPException(
                    status_code=404, detail=f"Piece {line_id} is not on this order"
                )
        for line in data.items:
            if line.item_id and not uow.items.get_by_id(line.item_id):
                raise HTTPException(
                    status_code=404,
                    detail=f"Item {line.item_id} not found in catalogue",
                )

        removed = [line for line in order.items if line.id not in set(sent_ids)]
        for line in removed:
            if not line.item_id:
                continue
            job = (
                uow.session.query(ProductionJob)
                .filter(
                    ProductionJob.order_id == order.id,
                    ProductionJob.item_id == line.item_id,
                    ProductionJob.status != "cancelled",
                )
                .first()
            )
            if job:
                raise HTTPException(
                    status_code=409,
                    detail=f"Job {job.job_number} is making this piece, so it cannot "
                    "be taken off the order. Change its quantity or notes instead",
                )

        if data.estimated_amount is not None:
            final = Decimal(order.final_amount or 0)
            if final <= 0 and data.estimated_amount < Decimal(order.advance_paid or 0):
                raise HTTPException(
                    status_code=400,
                    detail=f"The amount is less than the Rs {order.advance_paid} already paid",
                )
            order.estimated_amount = data.estimated_amount

        for line in removed:
            order.items.remove(line)  # delete-orphan removes the row
        for sent in data.items:
            if sent.id:
                row = on_order[sent.id]
                row.item_id = sent.item_id
                row.item_name = sent.item_name
                row.quantity = sent.quantity
                row.unit_price = sent.unit_price
                row.notes = sent.notes
            else:
                order.items.append(
                    OrderItem(
                        item_id=sent.item_id,
                        item_name=sent.item_name,
                        quantity=sent.quantity,
                        unit_price=sent.unit_price,
                        notes=sent.notes,
                    )
                )
        uow.session.flush()
        if order.status in ("confirmed", "in_production", "ready"):
            reservation_service.release(uow.session, order.id)
            reservation_service.set_aside(uow.session, order)
        uow.commit()
    logger.info("Pieces on order %s changed", order.order_number)
    return get_order(uow, order_id)
