import logging
import time
import uuid
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional, Tuple
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError, InternalError
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.models.customer import Customer
from app.models.item import Item
from app.models.order import Order
from app.models.sale import Sale
from app.models.sale_item import SaleItem
from app.models.sale_payment import SalePayment
from app.models.sale_return import SaleReturn
from app.repositories.base import AbstractUnitOfWork
from app.schemas.sale import SaleCreate, SalePaymentCreate
from app.services import (
    audit,
    demo_sale_service,
    gst,
    inventory_service,
    owner_alerts,
    reservation_service,
    stock_location_service,
    timber_sale_service,
)
from app.services.invoice_service import generate_invoice_number
from app.services.profit_service import IST_AHEAD, india_today
from app.utils.money import to_decimal

logger = logging.getLogger(__name__)

# what a bill's response needs to show its payments and credit notes
MONEY_LOAD = (
    selectinload(Sale.payments),
    selectinload(Sale.returns).selectinload(SaleReturn.items),
    selectinload(Sale.source_order),  # holds the money of a bill made from it
)


def q(value) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def derive_payment_state(sale: Sale) -> None:
    """payment_status and payment_method follow the un-voided payment rows, and the store
    credit given on returns, which settles the bill as a payment does."""
    paid = sale.amount_paid + sale.store_credit_total
    total = Decimal(sale.total_amount or 0)
    sale.payment_status = (
        "pending" if paid <= 0 else ("paid" if paid >= total else "partial")
    )
    if not sale.payments:  # an old bill paid before payment rows keeps its method
        return
    methods = {p.method for p in sale.live_payments}
    sale.payment_method = (
        None if not methods else (methods.pop() if len(methods) == 1 else "split")
    )


def _first_payments(sale: Sale, sale_data: SaleCreate, user_id: UUID) -> None:
    """Payments taken with the bill. Given: use them. Not given: the old fields, where
    only 'paid' + a method is a known amount (the whole bill)."""
    total = Decimal(sale.total_amount)
    if sale_data.payments:
        rows = [
            (q(p.amount), p.method, p.reference, p.note) for p in sale_data.payments
        ]
        if sum((r[0] for r in rows), Decimal("0")) > total:
            raise HTTPException(status_code=422, detail="More than the bill")
    elif sale_data.payment_status == "paid" and sale_data.payment_method and total > 0:
        rows = [(total, sale_data.payment_method, None, None)]
    else:
        if sale_data.payment_status == "pending":
            sale.payment_method = None  # a method with nothing paid is ignored
        return
    sale.payments = [
        SalePayment(
            id=uuid.uuid4(),
            amount=amount,
            method=method,
            reference=reference,
            note=note,
            paid_on=india_today(),
            created_by=user_id,
        )
        for amount, method, reference, note in rows
    ]
    derive_payment_state(sale)


def build_sale(
    uow: AbstractUnitOfWork,
    sale_data: SaleCreate,
    current_user_id: UUID,
    allow_negative_stock: bool = False,
    sale_id: Optional[UUID] = None,
) -> Tuple[Sale, bool]:
    """
    Build a sale and apply its stock movements WITHOUT committing.

    Shared by the REST path (create_sale_transaction, which commits and
    retries) and the offline sync path (which runs inside a nested
    transaction and is committed by the sync dispatcher).

    Args:
        uow: Unit of Work for database operations.
        sale_data: Items, discount and payment info.
        current_user_id: User creating the sale.
        allow_negative_stock: Record the sale even if stock is short (an
            offline counter sale has already handed the goods over).
        sale_id: Keep a client-chosen sale id (offline sales), else generate one.

    Returns:
        (sale, created). created is False when `client_id` matched an
        existing sale (idempotent replay): nothing was added.

    Raises:
        HTTPException: If the sale is empty, a quantity is invalid, an item is
            missing, or stock is short (unless allow_negative_stock).
    """
    if not sale_data.items:
        raise HTTPException(
            status_code=400, detail="Sale must contain at least one item"
        )

    # Total requested quantity per item. Built fresh on every call so a
    # retry can never double-count.
    item_requests: Dict[UUID, int] = {}
    timber_lines = [ln for ln in sale_data.items if ln.timber_lot_id]
    demo_lines = [ln for ln in sale_data.items if ln.demo_item_id]
    for item_data in sale_data.items:
        if item_data.timber_lot_id or item_data.demo_item_id:
            continue
        if item_data.quantity <= 0:
            raise HTTPException(
                status_code=400, detail="Quantity must be greater than zero"
            )
        item_requests[item_data.item_id] = (
            item_requests.get(item_data.item_id, 0) + item_data.quantity
        )

    # 2. Idempotency Check INSIDE transaction boundary
    if sale_data.client_id:
        existing_sale = uow.sales.get_by_client_id_eager(str(sale_data.client_id))
        if existing_sale:
            logger.info(f"Duplicate sale found for client_id {sale_data.client_id}")
            return existing_sale, False

    # Where it is sold: the location named, else the one Shop (else not placed).
    if sale_data.location_id is not None:
        location_id = stock_location_service.get_location(
            uow.session, sale_data.location_id
        ).id
    else:
        location_id = stock_location_service.default_shop_id(uow.session)

    # 3. Create Sale object (Wait to link items until they are validated)
    new_sale = Sale(
        id=sale_id or uuid.uuid4(),
        invoice_number=generate_invoice_number(uow.session),
        customer_id=sale_data.customer_id,
        user_id=current_user_id,
        client_id=sale_data.client_id,
        location_id=location_id,
        order_type=sale_data.order_type,
        discount=to_decimal(sale_data.discount),
        payment_method=sale_data.payment_method,
        payment_status=sale_data.payment_status,
        order_status=sale_data.order_status,
    )

    # 4. Stock update (via movement engine) and calculation preparation
    sub_total = to_decimal(0)
    tax_total = to_decimal(0)
    sale_items = []

    for item_id, qty in item_requests.items():
        # Deduction via inventory_service — creates 'finished_out' movement
        # If stock insufficient, raises 400. If concurrent update, uow.commit()
        # will raise StaleDataError, which is caught and retried below.
        item = inventory_service.remove_finished_goods(
            uow=uow,
            item_id=item_id,
            quantity=qty,
            sale_id=new_sale.id,
            created_by=current_user_id,
            allow_negative=allow_negative_stock,
            location_id=location_id,
        )

        # Calculations using the fetched item
        price_at_sale = to_decimal(item.selling_price)
        gst_percent = to_decimal(item.gst_percent)
        quantity = to_decimal(qty)

        line_base = price_at_sale * quantity
        line_tax = line_base * (gst_percent / to_decimal(100))

        sub_total += line_base
        tax_total += line_tax

        sale_item = SaleItem(
            id=uuid.uuid4(),
            sale_id=new_sale.id,
            item_id=item.id,
            quantity=qty,
            price_at_sale=price_at_sale,
            gst_percent=gst_percent,
            cgst_amount=line_tax / to_decimal(2),
            sgst_amount=line_tax / to_decimal(2),
            total_price=line_base + line_tax,
        )
        sale_items.append(sale_item)

    for data in timber_lines:  # timber: pieces off a lot, billed by its unit
        sale_item, base, tax = timber_sale_service.build_line(
            uow.session, data, location_id, current_user_id, new_sale.id
        )
        sub_total += base
        tax_total += tax
        sale_items.append(sale_item)

    for data in demo_lines:  # recovered from a demolished building
        sale_item, base, tax = demo_sale_service.build_line(
            uow.session, data, current_user_id, new_sale.id, new_sale.invoice_number
        )
        sub_total += base
        tax_total += tax
        sale_items.append(sale_item)

    customer = (
        uow.session.get(Customer, sale_data.customer_id)
        if sale_data.customer_id
        else None
    )
    gst.apply(uow.session, new_sale, sale_items, sale_data.place_of_supply, customer)

    discount = to_decimal(sale_data.discount)
    if discount < 0 or discount > sub_total + tax_total:
        # A negative discount would raise the bill; a bigger one would make it negative.
        raise HTTPException(
            status_code=400,
            detail="The discount cannot be negative or more than the bill",
        )
    new_sale.sub_total = sub_total
    new_sale.tax_total = tax_total
    new_sale.total_amount = sub_total + tax_total - discount
    if discount:  # GST is on what is really paid
        gst.discount_lines(new_sale, sale_items, q(new_sale.total_amount))
    if sale_data.counter_payment_id:  # Razorpay says what was paid, not the till
        from app.services import razorpay_service  # it imports this module's users

        razorpay_service.put_on_bill(
            uow.session, new_sale, sale_data.counter_payment_id, current_user_id
        )
        derive_payment_state(new_sale)
    else:
        _first_payments(new_sale, sale_data, current_user_id)

    # 5. Attach items and persist
    new_sale.items = sale_items
    uow.sales.add(new_sale)

    return new_sale, True


def create_sale_transaction(
    uow: AbstractUnitOfWork, sale_data: SaleCreate, current_user_id: UUID
) -> Sale:
    """
    Execute a complex sale transaction with concurrency protection.

    This method performs the following:
    1. Validates quantities and items.
    2. Checks for idempotency using `client_id`.
    3. Performs atomic database-level stock decrements with retries.
    4. Calculates line totals, taxes (CGST/SGST), and grand totals.
    5. Persists the sale and its items.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database operations.
        sale_data (SaleCreate): Payload including items, discount, and payment info.
        current_user_id (UUID): ID of the user creating the sale.

    Returns:
        Sale: The fully created and refreshed sale object.

    Raises:
        HTTPException: If stock is insufficient, items are missing, or a conflict persists.
    """

    max_retries = 5
    base_delay = 0.1

    for attempt in range(max_retries):
        try:
            sale, created = build_sale(uow, sale_data, current_user_id)
            if not created:
                return sale
            uow.commit()

            # Success - return refreshed object
            return uow.sales.get_by_id_eager(sale.id)

        except (StaleDataError, InternalError, IntegrityError) as e:
            # Handle potential concurrency issues with rollback and retry
            uow.rollback()
            logger.warning(
                f"Transaction conflict on attempt {attempt + 1}/{max_retries}: {str(e)}"
            )

            # If this was a UniqueViolation on client_id, a concurrent thread already
            # created the sale. Re-query immediately to honor idempotency.
            if sale_data.client_id and isinstance(e, IntegrityError):
                try:
                    existing_sale = uow.sales.get_by_client_id_eager(
                        str(sale_data.client_id)
                    )
                    if existing_sale:
                        return existing_sale
                except Exception:
                    pass  # Session might still be dirty; fall through to retry

            if attempt == max_retries - 1:
                raise HTTPException(
                    status_code=409,
                    detail="High concurrency error after multiple retries. Please try again.",
                ) from e

            # Exponential backoff
            time.sleep(base_delay * (2**attempt))

        except HTTPException:
            uow.rollback()
            raise
        except Exception as e:
            uow.rollback()
            logger.error(f"Unexpected error in create_sale_transaction: {str(e)}")
            raise


def get_all_sales(
    uow: AbstractUnitOfWork,
    limit: int = 50,
    offset: int = 0,
    customer_id: Optional[UUID] = None,
    date: Optional[str] = None,
    scope=None,
) -> List[Sale]:
    """
    Retrieve a list of sales with optional filtering and pagination.

    Loads related items and item details efficiently (eager loading).

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        limit (int): Maximum records to return.
        offset (int): Records to skip.
        customer_id (Optional[UUID]): Filter by customer.
        date (Optional[str]): Filter by date (YYYY-MM-DD).

    Returns:
        List[Sale]: List of sale records.
    """
    query = uow.sales.session.query(Sale).options(
        joinedload(Sale.items).joinedload(SaleItem.item), *MONEY_LOAD
    )

    if scope:  # narrows to the places the caller may see
        query = scope(query)

    if customer_id:
        query = query.filter(Sale.customer_id == customer_id)

    if date:
        from datetime import datetime

        from sqlalchemy import func

        try:
            target_date = datetime.strptime(date, "%Y-%m-%d").date()
            # the stamp is UTC; the day asked for is the day in India
            query = query.filter(func.date(Sale.created_at + IST_AHEAD) == target_date)
        except ValueError:
            pass

    # newest first: without an order the page is whatever the database finds first
    sales = query.order_by(Sale.created_at.desc()).limit(limit).offset(offset).all()
    return sales


def get_sale_by_id(uow: AbstractUnitOfWork, sale_id: UUID) -> Optional[Sale]:
    """
    Retrieve a specific sale by its unique ID, including all line items.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        sale_id (UUID): Unique identifier of the sale.

    Returns:
        Optional[Sale]: The sale object with items, or None if not found.
    """
    sale = (
        uow.sales.session.query(Sale)
        .options(joinedload(Sale.items).joinedload(SaleItem.item), *MONEY_LOAD)
        .filter(Sale.id == sale_id)
        .first()
    )
    return sale


def get_sale_items_by_id(uow: AbstractUnitOfWork, sale_id: UUID) -> List[SaleItem]:
    """
    Retrieve only the line items associated with a specific sale.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        sale_id (UUID): Unique identifier of the sale.

    Returns:
        List[SaleItem]: List of items in the sale.
    """
    return (
        uow.sales.session.query(SaleItem)
        .options(joinedload(SaleItem.item))
        .filter(SaleItem.sale_id == sale_id)
        .all()
    )


def cancel_sale(
    uow: AbstractUnitOfWork, sale_id: UUID, reason: str, user_id: Optional[UUID]
) -> Sale:
    """
    Cancel a bill and undo what it did, in one transaction:

      * every catalogue piece goes back on the shelf (and to the location it left),
        each with a stock movement pointing at the bill;
      * the bill stays in the bill history, marked cancelled, with who and why in the
        audit log. Sales reports and the profit report leave cancelled bills out, and
        the finance ledger reverses its entries on the next sync;
      * if the bill was made from an order, the order is freed to be billed again and
        its stock hold is set aside once more. The customer's payments on the order
        are not touched: that money is still the order's.

    Money the customer paid across the counter is treated as given back.
    """
    with uow:
        sale = (
            uow.session.query(Sale).filter(Sale.id == sale_id).with_for_update().first()
        )
        if not sale:
            raise HTTPException(status_code=404, detail="Sale not found")
        if (sale.order_status or "completed") == "cancelled":
            raise HTTPException(
                status_code=409, detail="This bill is already cancelled"
            )

        back = {}  # sale line -> units a return already put back on the shelf
        for ret in sale.returns:
            if ret.restocked:
                for r in ret.items:
                    back[r.sale_item_id] = back.get(r.sale_item_id, 0) + r.quantity
        lines = [
            (ln.item_id, ln.quantity - back.get(ln.id, 0))
            for ln in sale.items
            if ln.item_id and ln.quantity - back.get(ln.id, 0) > 0
        ]
        item_ids = sorted({item_id for item_id, _ in lines})
        if item_ids:  # lock in a fixed order so two cancellations cannot deadlock
            uow.session.query(Item).filter(Item.id.in_(item_ids)).order_by(
                Item.id
            ).with_for_update().all()
        for item_id, qty in lines:
            inventory_service.return_finished_goods(
                uow,
                item_id,
                qty,
                sale.id,
                f"Returned: bill {sale.invoice_number} cancelled",
                created_by=user_id,
                location_id=sale.location_id,
            )

        timber_sale_service.put_back(uow.session, sale, user_id)
        demo_sale_service.put_back(uow.session, sale)

        was = {
            "order_status": sale.order_status,
            "payment_status": sale.payment_status,
            "total_amount": sale.total_amount,
        }
        sale.order_status = "cancelled"

        order = (
            uow.session.query(Order)
            .filter(Order.sale_id == sale.id)
            .with_for_update()
            .first()
        )
        if order is not None:
            order.sale_id = None
            sale.client_id = None  # the order's id; frees it for a new bill
            if order.status in ("confirmed", "in_production", "ready"):
                reservation_service.set_aside(uow.session, order)

        owner_alerts.queue(
            uow.session,
            "bill_deleted",
            f"Bill {sale.invoice_number} deleted",
            f"Bill {sale.invoice_number} for Rs. {sale.total_amount} at "
            f"{owner_alerts.place(uow.session, sale.location_id)} was deleted by "
            f"{owner_alerts.person(uow.session, user_id)} on {owner_alerts.now_words()}.\n"
            f"Reason: {reason.strip()}",
        )
        audit.record(
            uow.session,
            user_id,
            "sales",
            sale.id,
            "cancel",
            old=was,
            new={"order_status": "cancelled", "reason": reason.strip()},
        )
        uow.commit()
    logger.info("Sale %s cancelled: %s", sale.invoice_number, reason)
    return uow.sales.get_by_id_eager(sale_id)


def update_sale(
    uow: AbstractUnitOfWork, sale_id: UUID, data, user_id: Optional[UUID]
) -> Sale:
    """
    Correct a bill's customer or payment details. What was sold, the prices and the
    stock taken off are fixed; to change those, cancel the bill and make a new one.
    The ledger picks the change up on the next sync (old entry reversed, new posted).
    """
    changes = data.model_dump(exclude_unset=True)
    with uow:
        sale = (
            uow.session.query(Sale).filter(Sale.id == sale_id).with_for_update().first()
        )
        if not sale:
            raise HTTPException(status_code=404, detail="Sale not found")
        if (sale.order_status or "completed") == "cancelled":
            raise HTTPException(
                status_code=409, detail="A cancelled bill cannot be edited"
            )
        if sale.payments and ({"payment_status", "payment_method"} & set(changes)):
            raise HTTPException(status_code=409, detail="Use the payments")
        if sale.order_type == "order" and (
            {"payment_status", "payment_method"} & set(changes)
        ):
            raise HTTPException(
                status_code=409,
                detail="This bill follows the payments recorded on its order; "
                "correct them there",
            )
        if "customer_id" in changes and changes["customer_id"] is not None:
            if not uow.session.get(Customer, changes["customer_id"]):
                raise HTTPException(status_code=404, detail="Customer not found")
        old = {k: getattr(sale, k) for k in changes}
        for key, value in changes.items():
            setattr(sale, key, value)
        audit.record(
            uow.session, user_id, "sales", sale.id, "update", old=old, new=changes
        )
        uow.commit()
    return uow.sales.get_by_id_eager(sale_id)


def locked_sale(uow: AbstractUnitOfWork, sale_id: UUID) -> Sale:
    sale = uow.session.query(Sale).filter(Sale.id == sale_id).with_for_update().first()
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found")
    return sale


def add_payment(
    uow: AbstractUnitOfWork,
    sale_id: UUID,
    data: SalePaymentCreate,
    user_id: Optional[UUID],
) -> Sale:
    """Take a payment on a bill. The row is locked so two payments at once cannot both
    pass the balance check; more than is left to pay is refused."""
    amount = q(data.amount)
    with uow:
        sale = locked_sale(uow, sale_id)
        if (sale.order_status or "completed") == "cancelled":
            raise HTTPException(
                status_code=409, detail="A cancelled bill cannot take payments"
            )
        if sale.order_type == "order":
            raise HTTPException(
                status_code=409,
                detail="This bill follows the payments recorded on its order",
            )
        balance = sale.balance_due
        if amount > balance:
            raise HTTPException(
                status_code=422,
                detail=f"The bill has only \u20b9{balance} left to pay",
            )
        sale.payments.append(
            SalePayment(
                id=uuid.uuid4(),
                amount=amount,
                method=data.method,
                reference=data.reference,
                note=data.note,
                paid_on=data.paid_on or india_today(),
                created_by=user_id,
            )
        )
        derive_payment_state(sale)
        audit.record(
            uow.session,
            user_id,
            "sales",
            sale.id,
            "payment_add",
            new={"amount": amount, "method": data.method},
        )
        uow.commit()
    return uow.sales.get_by_id_eager(sale_id)


def void_payment(
    uow: AbstractUnitOfWork,
    sale_id: UUID,
    payment_id: UUID,
    reason: str,
    user_id: Optional[UUID],
) -> Sale:
    """Take a wrong payment off the bill. It stays on record with the reason."""
    with uow:
        sale = locked_sale(uow, sale_id)
        payment = next((p for p in sale.payments if p.id == payment_id), None)
        if payment is None:
            raise HTTPException(status_code=404, detail="Payment not found")
        if payment.voided_at is not None:
            raise HTTPException(
                status_code=409, detail="This payment is already voided"
            )
        payment.voided_at = datetime.now(timezone.utc)
        payment.voided_by = user_id
        payment.void_reason = reason.strip()
        derive_payment_state(sale)
        audit.record(
            uow.session,
            user_id,
            "sales",
            sale.id,
            "payment_void",
            new={"payment_id": payment_id, "reason": reason.strip()},
        )
        uow.commit()
    return uow.sales.get_by_id_eager(sale_id)
