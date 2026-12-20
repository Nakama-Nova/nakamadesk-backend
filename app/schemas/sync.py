from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Optional, Union
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.sale import SalePaymentIn

# Upper bound on operations per /sync/push request. Keeps a single request's
# DB transaction bounded even for a legitimate-but-corrupted/runaway client
# outbox; matches /sync/pull's existing limit=500 cap.
MAX_SYNC_PUSH_OPERATIONS = 500


class SyncAction(str, Enum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"


class SaleItemPayload(BaseModel):
    """
    Schema for sale item data in a synchronization payload.
    """

    product_id: UUID
    quantity: int
    price: Decimal


class SalePayload(BaseModel):
    """
    Schema for sales transaction data in a synchronization payload.
    """

    id: Optional[UUID] = None
    # Offline counter sales may not know a customer id: send name/phone and the
    # server finds or creates the customer.
    customer_id: Optional[UUID] = None
    customer_name: Optional[str] = None
    customer_phone: Optional[str] = None
    items: List[SaleItemPayload]
    total_amount: Decimal
    payment_method: str
    invoice_number: Optional[str] = None
    # The place it was sold from. Left out, the one shop is used (as for a live sale).
    location_id: Optional[UUID] = None
    # A discount and split payments taken offline (all optional: older clients omit them)
    discount: Decimal = Decimal("0.00")
    payment_status: Optional[str] = None
    payments: Optional[List[SalePaymentIn]] = None


class SyncOperation(BaseModel):
    """
    Schema representing a single database operation for synchronization.
    """

    id: str  # Client's local operation ID / client_id
    entity: str  # only "sale" is accepted
    action: SyncAction  # only "create" is accepted
    # anything else is kept as sent, so it is refused by itself, not the whole batch
    payload: Union[SalePayload, Dict[str, Any]]
    updated_at: datetime
    # Who made this change on the client. The server records every change under the
    # token that pushes it, so a client that queued a change for user A must not push
    # it under user B's token; when this is sent, a mismatch is refused. Optional so
    # older clients keep working.
    user_id: Optional[UUID] = None

    @field_validator("payload", mode="before")
    @classmethod
    def validate_payload(cls, v, values):
        new_bill = (
            values.data.get("entity") == "sale"
            and values.data.get("action") == SyncAction.CREATE
        )
        return SalePayload(**v) if new_bill and isinstance(v, dict) else v


class SyncPushRequest(BaseModel):
    """
    Request schema for a batch of sync operations from a client.
    """

    operations: List[SyncOperation] = Field(..., max_length=MAX_SYNC_PUSH_OPERATIONS)


class SyncOperationResult(BaseModel):
    """
    Schema for describing the outcome of a single sync operation.
    """

    client_id: str
    record_id: Optional[UUID] = None
    status: str
    error: Optional[str] = None


class SyncPushResponse(BaseModel):
    """
    Response schema summarizing the results of a batch sync push.
    """

    sync_protocol_version: int = 1
    success: List[SyncOperationResult]
    failed: List[SyncOperationResult]


class SyncPullResponse(BaseModel):
    """
    Response schema providing new/updated data for client synchronization.
    """

    sync_protocol_version: int = 1
    items: List[Dict[str, Any]]
    sales: List[Dict[str, Any]]
    attendance: List[Dict[str, Any]]
    raw_materials: List[Dict[str, Any]]
    # Rows deleted since last_sync: {entity, record_id, deleted_at}.
    deleted: List[Dict[str, Any]] = []
