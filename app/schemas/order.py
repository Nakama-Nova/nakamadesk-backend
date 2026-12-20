"""
Pydantic schemas for the Order and OrderItem API endpoints.

Follows the same Base → Create → Update → Response pattern
used throughout the codebase.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

# ---------------------------------------------------------------------------
# Order Item schemas
# ---------------------------------------------------------------------------


class OrderItemCreate(BaseModel):
    """
    Schema for a single line item within a new order.

    Either item_id (standard catalogue item) or item_name
    (custom/bespoke item) must be provided, but not necessarily both.
    """

    item_id: Optional[UUID] = None
    item_name: Optional[str] = None
    quantity: int = Field(default=1, ge=1)
    unit_price: Decimal = Field(default=Decimal("0.00"), ge=0)
    notes: Optional[str] = None

    @model_validator(mode="after")
    def validate_item_identity(self) -> "OrderItemCreate":
        """Ensure at least one of item_id or item_name is provided."""
        if self.item_id is None and not self.item_name:
            raise ValueError(
                "Either item_id (standard) or item_name (custom) must be provided"
            )
        return self


class OrderItemEdit(OrderItemCreate):
    """
    One piece on an order being edited. Send `id` to change a piece that is already on
    the order; leave it out to add a new one.
    """

    id: Optional[UUID] = None


class OrderItemsUpdate(BaseModel):
    """
    The pieces an open order should have from now on: the whole list, not just the
    changes. A piece left out is removed. `estimated_amount` is the agreed price; leave
    it out to keep the price as it is.
    """

    items: List[OrderItemEdit] = Field(min_length=1, max_length=100)
    estimated_amount: Optional[Decimal] = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )


class OrderItemResponse(BaseModel):
    """Data Transfer Object for a single order line item."""

    id: UUID
    order_id: UUID
    item_id: Optional[UUID] = None
    item_name: Optional[str] = None
    quantity: int
    unit_price: Decimal
    notes: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Order schemas
# ---------------------------------------------------------------------------


class OrderCreate(BaseModel):
    """
    Schema for creating a new customer order.

    Validates order type and requires at least one line item.
    Custom orders can include a free-form JSON spec bag via custom_specs.
    """

    customer_id: Optional[UUID] = None
    order_type: str = Field(default="standard", pattern="^(standard|custom)$")
    items: List[OrderItemCreate] = Field(min_length=1)

    # Custom order fields
    custom_specs: Optional[Dict[str, Any]] = None
    reference_image_url: Optional[str] = None

    # Financials
    estimated_amount: Decimal = Field(default=Decimal("0.00"), ge=0)
    advance_paid: Decimal = Field(default=Decimal("0.00"), ge=0)

    # Dates
    expected_delivery: Optional[date] = None
    notes: Optional[str] = None
    partner_name: Optional[str] = Field(default=None, max_length=120)
    partner_commission_pct: Optional[Decimal] = Field(
        default=None, ge=0, le=100, max_digits=5, decimal_places=2
    )


class PaymentCreate(BaseModel):
    """Money received against an order (advance, instalment or the balance)."""

    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    method: Literal["cash", "upi", "bank", "cheque", "other"] = "cash"
    reference: Optional[str] = Field(default=None, max_length=80)
    note: Optional[str] = Field(default=None, max_length=200)
    paid_on: Optional[date] = None  # default: today
    location_id: Optional[UUID] = None  # where it was taken; default: the Shop


class PaymentResponse(BaseModel):
    id: UUID
    amount: Decimal
    method: str
    reference: Optional[str] = None
    note: Optional[str] = None
    paid_on: date
    created_at: datetime
    voided_at: Optional[datetime] = None
    void_reason: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class PaymentUpdate(BaseModel):
    """Correct a payment already recorded. Only the fields sent change."""

    amount: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=12, decimal_places=2
    )
    method: Optional[Literal["cash", "upi", "bank", "cheque", "other"]] = None
    reference: Optional[str] = Field(default=None, max_length=80)
    note: Optional[str] = Field(default=None, max_length=200)
    paid_on: Optional[date] = None


class PaymentVoid(BaseModel):
    """Why a payment is being taken off the order (it stays on record)."""

    reason: str = Field(min_length=3, max_length=300)


class OrderUpdate(BaseModel):
    """Staff edits to an order that is still open. Only the fields sent change."""

    estimated_amount: Optional[Decimal] = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )
    final_amount: Optional[Decimal] = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )
    expected_delivery: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    partner_name: Optional[str] = Field(default=None, max_length=120)
    partner_commission_pct: Optional[Decimal] = Field(
        default=None, ge=0, le=100, max_digits=5, decimal_places=2
    )


class OrderStatusUpdate(BaseModel):
    """Schema for updating the lifecycle status of an order."""

    status: str = Field(
        pattern="^(draft|confirmed|in_production|ready|delivered|cancelled)$"
    )
    notes: Optional[str] = None


class OrderResponse(BaseModel):
    """
    Data Transfer Object for a complete order, including all line items.

    Includes computed balance_due for convenience on the client.
    """

    id: UUID
    order_number: str
    customer_id: Optional[UUID] = None
    customer_name: Optional[str] = None
    customer_phone: Optional[str] = None
    order_type: str
    status: str
    sale_id: Optional[UUID] = None  # the bill made from this order
    invoice_number: Optional[str] = None

    custom_specs: Optional[Dict[str, Any]] = None
    reference_image_url: Optional[str] = None

    estimated_amount: Decimal
    advance_paid: Decimal
    final_amount: Decimal
    balance_due: Decimal = Decimal("0.00")

    expected_delivery: Optional[date] = None
    delivered_at: Optional[datetime] = None
    order_date: datetime
    created_by: Optional[UUID] = None  # None for guest web orders
    source: str = "pos"
    delivery_address: Optional[Dict[str, Any]] = None
    notes: Optional[str] = None
    partner_name: Optional[str] = None
    partner_commission_pct: Optional[Decimal] = None

    items: List[OrderItemResponse] = []
    payments: List[PaymentResponse] = []

    created_at: datetime
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def compute_balance_due(self) -> "OrderResponse":
        """Compute remaining balance = final_amount (or estimated) - advance_paid."""
        base = self.final_amount if self.final_amount > 0 else self.estimated_amount
        self.balance_due = max(Decimal("0.00"), base - self.advance_paid)
        return self


class OrderInvoiceRequest(BaseModel):
    """Make the bill for an order. Stock is checked unless told otherwise."""

    allow_negative_stock: bool = Field(
        default=False,
        description="Bill even if a piece is not in stock (the goods have already gone out)",
    )
    location_id: Optional[UUID] = Field(
        default=None,
        description="Where it is sold: the place whose till and stock it belongs to. "
        "Default: the Shop.",
    )


class OrderProgressPhotoResponse(BaseModel):
    id: UUID
    order_id: UUID
    stage: str
    note: Optional[str] = None
    uploaded_by: Optional[UUID] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
