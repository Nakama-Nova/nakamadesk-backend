"""
REST API routes for Order Management.

Exposes CRUD operations for customer orders following the
existing project conventions: RBAC via require(permission), UoW injection,
PEP 257 docstrings, and explicit role lists per endpoint.

RBAC design:
  - OWNER + MANAGER: full access (create, list, view, update status)
  - SALES: can create and view orders (no status updates)
"""

from typing import List, Optional
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from sqlalchemy.orm import Session

from app.db.deps import get_db, get_uow
from app.iam.service import require
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.order import (
    OrderCreate,
    OrderInvoiceRequest,
    OrderItemsUpdate,
    OrderProgressPhotoResponse,
    OrderResponse,
    OrderStatusUpdate,
    OrderUpdate,
    PaymentCreate,
    PaymentUpdate,
    PaymentVoid,
)
from app.schemas.sale import SaleResponse
from app.services import (
    enquiry_photo_service,
    order_invoice_service,
    order_progress_service,
    order_service,
)
from app.services.object_store import get_store_or_none

router = APIRouter(prefix="/orders", tags=["Orders"])


@router.post("/", response_model=OrderResponse, status_code=201)
def create_order(
    order_data: OrderCreate,
    current_user: User = Depends(require("sales:order:create")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Create a new customer order (standard or custom).

    Standard orders reference catalogue items via item_id.
    Custom orders carry free-form specs in custom_specs and/or
    a reference_image_url, with item_name describing the piece.

    RBAC: OWNER, MANAGER, SALES.

    Args:
        order_data (OrderCreate): Validated order payload.
        current_user (User): Authenticated user performing the action.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        OrderResponse: The fully created order with line items.
    """
    return order_service.create_order(uow, order_data, created_by=current_user.id)


@router.get("/", response_model=List[OrderResponse])
def list_orders(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: Optional[str] = Query(
        None,
        description="Filter by status: draft|confirmed|in_production|ready|delivered|cancelled",
    ),
    customer_id: Optional[UUID] = None,
    order_type: Optional[str] = Query(None, description="Filter: standard|custom"),
    source: Optional[str] = Query(None, description="Filter: pos|web"),
    search: Optional[str] = Query(
        None, description="Order number, customer name or phone contains this text"
    ),
    current_user: User = Depends(require("sales:order:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    List all orders with optional filtering and pagination.

    RBAC: OWNER, MANAGER, SALES.

    Args:
        limit (int): Maximum number of orders to return.
        offset (int): Number of orders to skip.
        status (Optional[str]): Filter by lifecycle status.
        customer_id (Optional[UUID]): Filter by customer.
        order_type (Optional[str]): Filter by 'standard' or 'custom'.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work.

    Returns:
        List[OrderResponse]: Matching orders with their line items.
    """
    return order_service.list_orders(
        uow,
        limit=limit,
        offset=offset,
        status=status,
        customer_id=customer_id,
        order_type=order_type,
        source=source,
        search=search,
    )


@router.get("/{order_id}/photos/{number}", response_class=Response)
def order_photo(
    order_id: UUID,
    number: int,
    current_user: User = Depends(require("sales:order:read")),
    store=Depends(get_store_or_none),
    db: Session = Depends(get_db),
):
    """A picture the customer sent with a website request (custom_specs["photos"])."""
    return Response(
        enquiry_photo_service.read(db, order_id, number, store),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get(
    "/{order_id}/progress-photos", response_model=List[OrderProgressPhotoResponse]
)
def list_progress_photos(
    order_id: UUID,
    current_user: User = Depends(require("sales:order:read")),
    db: Session = Depends(get_db),
):
    """List workshop progress photos for an order."""
    return order_progress_service.list_for_order(db, order_id)


@router.post(
    "/{order_id}/progress-photos",
    response_model=OrderProgressPhotoResponse,
    status_code=201,
)
def add_progress_photo(
    order_id: UUID,
    stage: str = Form(..., max_length=40),
    note: Optional[str] = Form(default=None, max_length=300),
    file: UploadFile = File(...),
    current_user: User = Depends(require("sales:order:update")),
    store=Depends(get_store_or_none),
    db: Session = Depends(get_db),
):
    """Upload a workshop progress photo for an order."""
    data = file.file.read(order_progress_service.MAX_BYTES + 1)
    return order_progress_service.add(
        db,
        order_id,
        stage,
        note,
        file.content_type or "",
        data,
        current_user.id,
        store,
    )


@router.get("/{order_id}/progress-photos/{photo_id}/image", response_class=Response)
def get_progress_photo_image(
    order_id: UUID,
    photo_id: UUID,
    current_user: User = Depends(require("sales:order:read")),
    store=Depends(get_store_or_none),
    db: Session = Depends(get_db),
):
    """Fetch a workshop progress photo image (staff)."""
    return Response(
        order_progress_service.read_image_for_staff(db, order_id, photo_id, store),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.delete("/{order_id}/progress-photos/{photo_id}", status_code=204)
def delete_progress_photo(
    order_id: UUID,
    photo_id: UUID,
    current_user: User = Depends(require("sales:order:update")),
    store=Depends(get_store_or_none),
    db: Session = Depends(get_db),
):
    """Remove a workshop progress photo."""
    order_progress_service.delete(db, order_id, photo_id, store)
    return Response(status_code=204)


@router.get("/{order_id}", response_model=OrderResponse)
def get_order(
    order_id: UUID,
    current_user: User = Depends(require("sales:order:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve a specific order by its unique ID.

    RBAC: OWNER, MANAGER, SALES.

    Args:
        order_id (UUID): Unique identifier of the order.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work.

    Returns:
        OrderResponse: Detailed order information with line items.

    Raises:
        HTTPException 404: If the order does not exist.
    """
    order = order_service.get_order(uow, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@router.patch("/{order_id}/status", response_model=OrderResponse)
def update_order_status(
    order_id: UUID,
    update_data: OrderStatusUpdate,
    background: BackgroundTasks,
    current_user: User = Depends(require("sales:order:update")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Transition an order to a new lifecycle status.

    Enforces forward-only state machine transitions:
        draft → confirmed → in_production → ready → delivered
        Any → cancelled

    RBAC: OWNER, MANAGER only (SALES cannot change order status).

    Args:
        order_id (UUID): Unique identifier of the order.
        update_data (OrderStatusUpdate): New status and optional note.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work.

    Returns:
        OrderResponse: The updated order.

    Raises:
        HTTPException 404: If order not found.
        HTTPException 400: If the transition is not permitted.
    """
    return order_service.update_order_status(uow, order_id, update_data, background)


@router.post("/{order_id}/payments", response_model=OrderResponse, status_code=201)
def add_order_payment(
    order_id: UUID,
    data: PaymentCreate,
    background: BackgroundTasks,
    current_user: User = Depends(require("sales:order:payment_add")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Record money received against an order (advance, instalment or the balance).
    The order's advance_paid becomes the sum of its payments. RBAC: OWNER, MANAGER, SALES.
    """
    return order_service.add_payment(uow, order_id, data, current_user.id, background)


@router.patch("/{order_id}", response_model=OrderResponse)
def update_order(
    order_id: UUID,
    data: OrderUpdate,
    current_user: User = Depends(require("sales:order:update")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Edit the amounts, expected delivery or notes of an open order. RBAC: OWNER, MANAGER."""
    return order_service.update_order(uow, order_id, data)


@router.post("/{order_id}/invoice", response_model=SaleResponse, status_code=201)
def invoice_order(
    order_id: UUID,
    response: Response,
    req: OrderInvoiceRequest = Body(default_factory=OrderInvoiceRequest),
    current_user: User = Depends(require("sales:order:invoice")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Make the bill (invoice) for an order: its pieces at the prices agreed on the order,
    stock taken off for catalogue pieces, the payments already received carried over, and
    the order linked to the bill. Asking again returns the same bill (200).

    RBAC: OWNER, MANAGER, SALES.
    """
    sale, created = order_invoice_service.invoice_order(
        uow,
        order_id,
        current_user.id,
        allow_negative_stock=req.allow_negative_stock,
        location_id=req.location_id,
    )
    if not created:
        response.status_code = 200
    return sale


@router.put("/{order_id}/items", response_model=OrderResponse)
def edit_order_items(
    order_id: UUID,
    data: OrderItemsUpdate,
    current_user: User = Depends(require("sales:order:update")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Change the pieces on an open order: send the whole list (a piece with its `id` is
    changed, one without is added, one left out is removed) and, if the price moved,
    the new `estimated_amount`. Stock held for a confirmed order follows. Refused for a
    billed, delivered or cancelled order (409), and for taking off a piece that has a
    production job. RBAC: OWNER, MANAGER.
    """
    return order_service.update_items(uow, order_id, data)


@router.patch("/{order_id}/payments/{payment_id}", response_model=OrderResponse)
def edit_order_payment(
    order_id: UUID,
    payment_id: UUID,
    data: PaymentUpdate,
    current_user: User = Depends(require("sales:order:payment_edit")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Correct a payment's amount, method, reference, note or date. RBAC: OWNER."""
    return order_service.update_payment(uow, order_id, payment_id, data)


@router.post("/{order_id}/payments/{payment_id}/void", response_model=OrderResponse)
def void_order_payment(
    order_id: UUID,
    payment_id: UUID,
    data: PaymentVoid,
    current_user: User = Depends(require("sales:order:payment_void")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Take a wrong payment off the order. It stays on record with the reason; the order's
    paid total, its bill and the finance ledger follow. RBAC: OWNER.
    """
    return order_service.void_payment(
        uow, order_id, payment_id, data.reason, current_user.id
    )


@router.delete("/{order_id}", status_code=204)
def delete_order(
    order_id: UUID,
    current_user: User = Depends(require("sales:order:delete")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Delete an order that never went anywhere. One with a bill, payments, production jobs
    or letters is kept (409): cancel it instead. Stock held for it is released.
    RBAC: OWNER, MANAGER.
    """
    order_service.delete_order(uow, order_id)
    return Response(status_code=204)


@router.get("/{order_id}/care-certificate")
def get_care_certificate(
    order_id: UUID,
    current_user: User = Depends(require("sales:order:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Download the Wood Authenticity & Care Certificate PDF for an order."""
    import re

    from app.services.care_certificate_service import generate_care_certificate_pdf

    order = order_service.get_order(uow, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    pdf_bytes = generate_care_certificate_pdf(order)
    safe_num = re.sub(r"[^A-Za-z0-9._-]", "_", order.order_number or "order")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_num}-care-certificate.pdf"'
        },
    )
