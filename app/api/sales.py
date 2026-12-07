import re
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from app.db.deps import get_uow
from app.iam import service as iam
from app.iam.service import Access, require_place
from app.models.sale import Sale
from app.models.sale import Sale as SaleRow
from app.repositories.base import AbstractUnitOfWork
from app.schemas.sale import (
    EwayIn,
    ReturnCreate,
    ReturnResponse,
    SaleCreate,
    SaleItemResponse,
    SalePaymentCreate,
    SalePaymentVoid,
    SaleResponse,
    SaleUpdate,
)
from app.services import (
    eway,
    gst,
    pos_service,
    sale_returns_service,
    stock_location_service,
    timber_sale_service,
)
from app.services.sales_service import (
    add_payment,
    cancel_sale,
    create_sale_transaction,
    get_all_sales,
    get_sale_by_id,
    get_sale_items_by_id,
    update_sale,
    void_payment,
)

router = APIRouter(prefix="/sales", tags=["Sales"])


def _in_place(acc: Access, uow, sale_id: UUID) -> None:
    """403 unless the caller's right covers where this bill was sold (a missing bill
    falls through to the 404 the route already gives)."""
    row = uow.session.query(Sale.location_id).filter(Sale.id == sale_id).first()
    if row:
        acc.check(row[0])


@router.post("/", response_model=SaleResponse)
def create_sale(
    sale_data: SaleCreate,
    acc: Access = Depends(require_place("sales:sale:create")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Create a new sale transaction and update inventory levels.

    RBAC: Restricted to OWNER, MANAGER, and SALES roles.

    Args:
        sale_data (SaleCreate): Payload containing sale details and items.
        current_user (User): Authenticated user performing the action.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        SaleResponse: The created sale object.

    Raises:
        HTTPException: If stock is insufficient or validation fails.
    """
    # the place it is sold from: the one named, else the Shop (as the service picks it)
    place = sale_data.location_id or stock_location_service.default_shop_id(uow.session)
    acc.check(place)
    if any(line.demo_item_id for line in sale_data.items) and not iam.allowed(
        uow.session, acc.user, "demolition:building:write"
    ):
        raise HTTPException(
            status_code=403,
            detail="Only someone who handles demolition may sell what was recovered",
        )
    retry = (
        sale_data.client_id
        and uow.session.query(SaleRow.id)
        .filter(SaleRow.client_id == sale_data.client_id)
        .first()
    )
    if (
        sale_data.order_type == "in-store" and not retry
    ):  # a resent bill is not a new sale
        pos_service.require_open_till(uow.session, place)
    return create_sale_transaction(uow, sale_data, acc.user.id)


@router.get("/tax-state")
def tax_state(
    _: Access = Depends(require_place("sales:sale:create")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The shop's GST state, so the counter can show IGST before the bill is saved."""
    return {"shop_state": gst.shop_state(uow.session)}


@router.get("/timber-lots")
def timber_lots_for_sale(
    place_id: Optional[UUID] = None,
    q: Optional[str] = Query(None, max_length=60),
    acc: Access = Depends(require_place("sales:sale:create")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Timber in stock at a place, for the New Bill picker (a cashier needs no depot rights)."""
    place = place_id or stock_location_service.default_shop_id(uow.session)
    acc.check(place)
    return timber_sale_service.lots_for_sale(uow.session, place, q)


@router.get("/", response_model=List[SaleResponse])
def get_sales(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    customer_id: Optional[UUID] = None,
    date: str = None,
    acc: Access = Depends(require_place("sales:sale:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve a list of all sales with optional filtering and pagination.

    RBAC: Restricted to OWNER, MANAGER, and SALES roles.

    Args:
        limit (int): Maximum number of sales to return.
        offset (int): Number of sales to skip.
        customer_id (Optional[UUID]): Filter by a specific customer.
        date (str): Filter by a specific date (ISO format).
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        List[SaleResponse]: List of sales matching the criteria.
    """
    return get_all_sales(
        uow,
        limit=limit,
        offset=offset,
        customer_id=customer_id,
        date=date,
        scope=lambda q: acc.narrow(q, Sale.location_id),
    )


@router.get("/{sale_id}", response_model=SaleResponse)
def get_sale(
    sale_id: UUID,
    acc: Access = Depends(require_place("sales:sale:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve details of a specific sale by its unique ID.

    RBAC: Restricted to OWNER, MANAGER, and SALES roles.

    Args:
        sale_id (UUID): Unique ID of the sale.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        SaleResponse: Detailed information about the sale.

    Raises:
        HTTPException: If the sale is not found.
    """
    sale = get_sale_by_id(uow, sale_id)
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found")
    acc.check(sale.location_id)
    return sale


@router.get("/{sale_id}/items", response_model=List[SaleItemResponse])
def get_sale_items(
    sale_id: UUID,
    acc: Access = Depends(require_place("sales:sale:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve all line items associated with a specific sale.

    RBAC: Restricted to OWNER, MANAGER, and SALES roles.

    Args:
        sale_id (UUID): Unique ID of the sale.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        List[SaleItemResponse]: List of items in the sale.
    """
    _in_place(acc, uow, sale_id)
    return get_sale_items_by_id(uow, sale_id)


@router.patch("/{sale_id}", response_model=SaleResponse)
def edit_sale(
    sale_id: UUID,
    data: SaleUpdate,
    acc: Access = Depends(require_place("sales:sale:edit")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Correct a bill's customer or payment details. What was sold and at what price is
    fixed: to change that, cancel the bill and make a new one. RBAC: OWNER, MANAGER.
    """
    _in_place(acc, uow, sale_id)
    return update_sale(uow, sale_id, data, acc.user.id)


@router.delete("/{sale_id}", response_model=SaleResponse)
def delete_sale(
    sale_id: UUID,
    reason: str = Query(min_length=3, max_length=300),
    acc: Access = Depends(require_place("sales:sale:delete")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Delete a bill: the stock it took comes back (to the same location, with a stock
    movement for each piece), the bill stays in the history marked cancelled with the
    reason, the reports stop counting it, and the finance ledger reverses it on the
    next sync. A bill made from an order frees the order to be billed again.
    RBAC: OWNER only.
    """
    _in_place(acc, uow, sale_id)
    return cancel_sale(uow, sale_id, reason, acc.user.id)


@router.post("/{sale_id}/payments", response_model=SaleResponse)
def add_sale_payment(
    sale_id: UUID,
    data: SalePaymentCreate,
    acc: Access = Depends(require_place("sales:payment:add")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Take a payment on a bill (part or all of what is left). Status and method follow."""
    _in_place(acc, uow, sale_id)
    return add_payment(uow, sale_id, data, acc.user.id)


@router.post("/{sale_id}/payments/{payment_id}/void", response_model=SaleResponse)
def void_sale_payment(
    sale_id: UUID,
    payment_id: UUID,
    data: SalePaymentVoid,
    acc: Access = Depends(require_place("sales:payment:void")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Take a wrong payment off the bill; it stays on record with the reason."""
    _in_place(acc, uow, sale_id)
    return void_payment(uow, sale_id, payment_id, data.reason, acc.user.id)


@router.post("/{sale_id}/returns", response_model=ReturnResponse)
def create_sale_return(
    sale_id: UUID,
    data: ReturnCreate,
    acc: Access = Depends(require_place("sales:sale:return")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Take goods back from a bill: a credit note, the refund and (optionally) stock."""
    _in_place(acc, uow, sale_id)
    return sale_returns_service.create_return(uow, sale_id, data, acc.user.id)


def _bill(acc: Access, uow, sale_id: UUID) -> Sale:
    sale = uow.session.get(Sale, sale_id)
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found")
    acc.check(sale.location_id)
    return sale


@router.get("/{sale_id}/eway")
def get_eway(
    sale_id: UUID,
    acc: Access = Depends(require_place("sales:sale:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Whether this bill's timber needs an e-way bill, and the figures to enter for one."""
    return eway.summary(uow.session, _bill(acc, uow, sale_id))


@router.get("/{sale_id}/eway/file")
def get_eway_file(
    sale_id: UUID,
    acc: Access = Depends(require_place("sales:sale:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The JSON file to upload on ewaybillgst.gov.in, or a list of what is still missing."""
    sale = _bill(acc, uow, sale_id)
    data, missing = eway.upload_file(uow.session, sale)
    if missing:
        raise HTTPException(status_code=400, detail=" ".join(missing))
    name = re.sub(r"[^A-Za-z0-9-]", "-", sale.invoice_number)
    return JSONResponse(
        data,
        headers={"Content-Disposition": f'attachment; filename="eway-{name}.json"'},
    )


@router.put("/{sale_id}/eway")
def save_eway(
    sale_id: UUID,
    body: EwayIn,
    acc: Access = Depends(require_place("sales:sale:create")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Keep the vehicle, distance, destination state and the e-way bill number. Only what
    is sent changes."""
    sale = _bill(acc, uow, sale_id)
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(sale, f"eway_{key}" if key != "eway_bill_no" else key, value)
    uow.commit()
    return eway.summary(uow.session, sale)


@router.get("/{sale_id}/returns", response_model=List[ReturnResponse])
def get_sale_returns(
    sale_id: UUID,
    acc: Access = Depends(require_place("sales:sale:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The credit notes on a bill, newest first."""
    _in_place(acc, uow, sale_id)
    return sale_returns_service.list_returns(uow, sale_id)
