"""
Offline sync.

Push does one thing: it records bills the desktop till made while it had no network.
Everything else is changed through the normal routes, which have their own permissions,
stock movements and audit lines. Pull sends back what changed since the last sync.
"""

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional, Tuple
from uuid import UUID

from app.iam import service as iam
from app.models.attendance import Attendance
from app.models.customer import Customer
from app.models.item import Item
from app.models.raw_material import RawMaterial
from app.models.sale import Sale
from app.models.sync import SyncLog, SyncTombstone
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.sale import SaleCreate, SaleItemCreate
from app.schemas.sync import (
    SyncAction,
    SyncOperation,
    SyncOperationResult,
    SyncPullResponse,
    SyncPushResponse,
)
from app.services import sales_service

logger = logging.getLogger(__name__)

ONLY_NEW_BILLS = "Offline sync only records new bills. Make this change while online."

# Who may pull each entity (same as its REST GET routes). Items come with cost fields
# hidden unless the person has items:cost:read; attendance is own-rows-only unless they
# have attendance:record:read_all.
PULL_ACTIONS = {
    "sale": "sales:sale:read",
    "item": "items:item:read",
    "raw_material": "inventory:raw_material:read",
    "attendance": "attendance:record:read_own",
}


def _can(uow: AbstractUnitOfWork, user: User, action: str) -> bool:
    return iam.allowed(uow.session, user, action)


# --------------------------------------------------------------------------- push


def _customer_id(uow: AbstractUnitOfWork, data: dict) -> Optional[UUID]:
    """Explicit customer_id, else find-or-create by phone, else walk-in."""
    if data.get("customer_id"):
        return data["customer_id"]
    phone = (data.get("customer_phone") or "").strip()
    if not phone:
        return None
    customer = uow.session.query(Customer).filter(Customer.phone == phone).first()
    if not customer:
        customer = Customer(
            name=(data.get("customer_name") or "Walk-in Customer").strip(),
            phone=phone,
        )
        uow.session.add(customer)
        uow.flush()
    return customer.id


def _record_sale(uow: AbstractUnitOfWork, op: SyncOperation, user: User) -> UUID:
    """
    An offline counter sale goes through the same sales logic as the REST API (stock
    ledger, tax, consecutive bill number), not a raw row insert.

    The goods have already left the shop, so it is recorded even when server stock is
    short (stock goes negative and is logged). Server prices are authoritative; the
    price the client saw is not used.
    """
    data = op.payload.model_dump(exclude_unset=True)
    try:
        client_id = UUID(str(op.id))
    except ValueError:
        client_id = None  # non-UUID client id: the SyncLog still dedupes

    sale_id = data.get("id")
    existing = uow.sales.get_by_id(sale_id) if sale_id else None
    if existing is not None and existing.user_id == user.id:
        return existing.id  # replay under a different op id

    sale_data = SaleCreate(
        customer_id=_customer_id(uow, data),
        client_id=client_id,
        items=[
            SaleItemCreate(item_id=line["product_id"], quantity=line["quantity"])
            for line in data.get("items", [])
        ],
        payment_method=data.get("payment_method"),
        location_id=data.get("location_id"),
        discount=data.get("discount") or 0,
        payment_status=data.get("payment_status") or "pending",
        payments=data.get("payments"),
    )
    sale, _ = sales_service.build_sale(
        uow, sale_data, user.id, allow_negative_stock=True, sale_id=sale_id
    )
    # when the sale happened, not when it synced
    sale.updated_at = op.updated_at.astimezone(timezone.utc).replace(tzinfo=None)
    uow.flush()  # surface FK/unique errors inside this op's nested transaction
    return sale.id


def _execute(
    uow: AbstractUnitOfWork, op: SyncOperation, user: User
) -> Tuple[Optional[UUID], Optional[str]]:
    """(bill id, error message), inside a savepoint so one bad bill stops only itself."""
    try:
        with uow.begin_nested():
            return _record_sale(uow, op, user), None
    except Exception:
        # The real exception stays in the server log; the client gets a plain message
        # that cannot leak constraint or column names (issue #19).
        logger.exception("Could not record offline bill (client_id=%s)", op.id)
        return None, "An internal error occurred while processing this operation"


def _execute_challan(
    uow: AbstractUnitOfWork, op: SyncOperation, current_user: User
) -> Tuple[Optional[UUID], Optional[str]]:
    """Record a queued delivery challan created while offline."""
    from app.services.invoice_numbers import numbered

    from app.api.challans import ChallanIn
    from app.models.challan import DeliveryChallan
    from app.services.letter_service import get_profile
    from app.services.profit_service import india_today

    try:
        raw = op.payload if isinstance(op.payload, dict) else {}
        data = ChallanIn(**raw)
        db = uow.session
        if data.sale_id and not db.get(Sale, data.sale_id):
            return None, "Bill not found"
        issued_on = data.issued_on or india_today()
        challan = DeliveryChallan(
            number=numbered(db, "DC", issued_on),
            issued_on=issued_on,
            letterhead=get_profile(db),
            lines=[x.model_dump(mode="json") for x in data.lines],
            created_by=current_user.id,
            **data.model_dump(exclude={"lines", "issued_on"}),
        )
        db.add(challan)
        db.flush()
        return challan.id, None
    except ValueError as e:
        return None, str(e)
    except Exception:
        logger.exception("Could not record offline challan (client_id=%s)", op.id)
        return None, "An internal error occurred while processing this operation"


def _execute_stock_adjust(
    uow: AbstractUnitOfWork, op: SyncOperation, current_user: User
) -> Tuple[Optional[UUID], Optional[str]]:
    """Record a queued stock adjustment / count made while offline."""
    from app.schemas.stock import StockUpdate
    from app.services import inventory_service

    try:
        raw = dict(op.payload) if isinstance(op.payload, dict) else {}
        raw_item_id = raw.pop("item_id", None)
        if not raw_item_id:
            return None, "item_id is required"
        item_id = UUID(str(raw_item_id))
        stock_update = StockUpdate(**raw)
        inventory_service.update_item_stock(
            uow, item_id, stock_update, created_by=current_user.id
        )
        return item_id, None
    except ValueError as e:
        return None, str(e)
    except Exception as e:
        if hasattr(e, "detail"):
            return None, str(e.detail)
        logger.exception("Could not record offline stock adjust (client_id=%s)", op.id)
        return None, "An internal error occurred while processing this operation"


def _log(
    uow: AbstractUnitOfWork,
    op: SyncOperation,
    record_id: Optional[UUID],
    status: str,
    error: Optional[str],
) -> None:
    """One row per client operation, so the same change sent twice is recorded once."""
    payload_json = (
        op.payload
        if isinstance(op.payload, dict)
        else op.payload.model_dump(mode="json")
    )
    existing = uow.sync_logs.get_by_client_id(op.id)
    if existing:
        existing.status = status
        existing.record_id = record_id or existing.record_id
        existing.error_message = error
        return
    uow.sync_logs.add(
        SyncLog(
            client_id=op.id,
            entity=op.entity,
            record_id=record_id or uuid.uuid4(),
            action=op.action,
            payload=payload_json,
            status=status,
            error_message=error,
        )
    )


def process_push_sync(
    uow: AbstractUnitOfWork, operations: List[SyncOperation], current_user: User
) -> SyncPushResponse:
    """Record offline bills, delivery challans, and stock adjustments in the batch."""
    success: List[SyncOperationResult] = []
    failed: List[SyncOperationResult] = []

    def result(op, record_id, status, error=None):
        (success if status == "success" else failed).append(
            SyncOperationResult(
                client_id=op.id, record_id=record_id, status=status, error=error
            )
        )

    for op in operations:
        done = uow.sync_logs.get_by_client_id(op.id)
        if done and done.status == "success":
            result(op, done.record_id, "success")
        elif op.action != SyncAction.CREATE or op.entity not in (
            "sale",
            "challan",
            "stock_adjust",
        ):
            result(op, None, "failed", ONLY_NEW_BILLS)
        elif op.user_id is not None and op.user_id != current_user.id:
            # its own status, so the client keeps it queued for the right user
            result(
                op,
                None,
                "wrong_user",
                "This change was made by a different user. Sign in as that user to send it.",
            )
        elif op.entity == "sale" and not _can(uow, current_user, "sales:sale:create"):
            result(op, None, "failed", "Access denied: your role may not make bills")
        elif op.entity == "challan" and not _can(
            uow, current_user, "sales:sale:create"
        ):
            result(
                op, None, "failed", "Access denied: your role may not issue challans"
            )
        elif op.entity == "stock_adjust" and not _can(
            uow, current_user, "items:stock:adjust"
        ):
            result(
                op,
                None,
                "failed",
                "Access denied: your role may not adjust stock",
            )
        else:
            if op.entity == "challan":
                record_id, error = _execute_challan(uow, op, current_user)
            elif op.entity == "stock_adjust":
                record_id, error = _execute_stock_adjust(uow, op, current_user)
            else:
                record_id, error = _execute(uow, op, current_user)
            status = "failed" if error else "success"
            _log(uow, op, record_id, status, error)
            result(op, record_id, status, error)

    uow.commit()
    return SyncPushResponse(success=success, failed=failed)


# --------------------------------------------------------------------------- pull


def pull_sync(
    uow: AbstractUnitOfWork,
    last_sync: datetime,
    current_user: User,
    limit: int = 100,
    offset: int = 0,
) -> SyncPullResponse:
    """
    Retrieve incremental updates from the server since the client's last synchronization.

    Enables clients to update their local database with new or modified records.
    Uses eager loading (joinedload) to prevent N+1 queries for sales items.

    Args:
        uow (AbstractUnitOfWork): Unit of Work.
        last_sync (datetime): Timestamp of the last successful sync.
        current_user (User): Who is pulling; limits what they may read.
        limit (int): Maximum records per entity.
        offset (int): Records to skip.

    Returns:
        SyncPullResponse: Dictionaries of changed items, sales, attendance, and materials.
    """
    # Enforce global max limit for stability
    limit = min(limit, 100)

    def may_read(entity: str) -> bool:
        return _can(uow, current_user, PULL_ACTIONS[entity])

    # helper row to dict
    def to_dict_list(rows):
        res = []
        for r in rows:
            # Basic columns
            d = {c.name: getattr(r, c.name) for c in r.__table__.columns}

            # Handle nested relationships if they exist (e.g. Sale -> items)
            if isinstance(r, Sale):
                d["items"] = []
                for item in r.items:
                    item_dict = {
                        c.name: getattr(item, c.name) for c in item.__table__.columns
                    }
                    d["items"].append(item_dict)

            res.append(d)
        return res

    # Optimization: Use joinedload to fetch sale items in a single hit (Issue #15)
    from sqlalchemy.orm import joinedload

    items = (
        uow.session.query(Item)
        .filter(Item.updated_at > last_sync)
        .order_by(Item.updated_at, Item.id)
        .limit(limit)
        .offset(offset)
        .all()
        if may_read("item")
        else []
    )
    sales = (
        uow.session.query(Sale)
        .options(joinedload(Sale.items))
        .filter(Sale.updated_at > last_sync)
        .order_by(Sale.updated_at, Sale.id)
        .limit(limit)
        .offset(offset)
        .all()
        if may_read("sale")
        else []
    )
    attendance_q = uow.session.query(Attendance).filter(
        Attendance.updated_at > last_sync
    )
    if not _can(uow, current_user, "attendance:record:read_all"):
        attendance_q = attendance_q.filter(Attendance.user_id == current_user.id)
    attendance = (
        attendance_q.order_by(Attendance.updated_at, Attendance.id)
        .limit(limit)
        .offset(offset)
        .all()
        if may_read("attendance")
        else []
    )
    raw_materials = (
        uow.session.query(RawMaterial)
        .filter(RawMaterial.updated_at > last_sync)
        .order_by(RawMaterial.updated_at, RawMaterial.id)
        .limit(limit)
        .offset(offset)
        .all()
        if may_read("raw_material")
        else []
    )

    readable = [e for e in PULL_ACTIONS if may_read(e)]
    deleted = (
        uow.session.query(SyncTombstone)
        .filter(
            SyncTombstone.deleted_at > last_sync,
            SyncTombstone.entity.in_(readable),
        )
        .order_by(SyncTombstone.deleted_at, SyncTombstone.id)
        .limit(limit)
        .offset(offset)
        .all()
    )

    item_dicts = to_dict_list(items)
    if not _can(uow, current_user, "items:cost:read"):
        # what an item cost is for the owner and managers only (as on GET /items)
        for d in item_dicts:
            d["purchase_price"] = Decimal("0.00")
            d["production_cost"] = Decimal("0.00")
            d["profit_percent"] = None

    return SyncPullResponse(
        deleted=[
            {
                "entity": t.entity,
                "record_id": str(t.record_id),
                "deleted_at": t.deleted_at.isoformat(),
            }
            for t in deleted
        ],
        items=item_dicts,
        sales=to_dict_list(sales),
        attendance=to_dict_list(attendance),
        raw_materials=to_dict_list(raw_materials),
    )
