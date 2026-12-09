from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TimberUnit = Literal["cft", "rft", "piece", "kg"]


class OffcutIn(BaseModel):
    """A usable piece of timber that stays in (or comes back to) stock as its own lot.
    Width, thickness and girth left out are the same as the lot it was cut from."""

    length_ft: Decimal = Field(gt=0, max_digits=8, decimal_places=2)
    width_in: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=8, decimal_places=2
    )
    thickness_in: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=8, decimal_places=2
    )
    girth_in: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=8, decimal_places=2
    )
    pieces: int = Field(default=1, gt=0, le=100000)


class SaleItemCreate(BaseModel):
    """
    One line of a new sale: a catalogue product (item_id + quantity), or timber from a lot
    (timber_lot_id + quantity = pieces, billed by `unit` at `rate`).
    """

    item_id: Optional[UUID] = None
    quantity: int
    # timber: unit is cft, rft (running foot), piece or kg. timber_qty is the units billed;
    # left out it is worked out (volume, length x pieces, pieces); kg must be weighed.
    timber_lot_id: Optional[UUID] = None
    unit: Optional[TimberUnit] = None
    rate: Optional[Decimal] = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    timber_qty: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=12, decimal_places=3
    )
    charge: Decimal = Field(default=Decimal("0"), ge=0, max_digits=10, decimal_places=2)
    charge_note: Optional[str] = Field(default=None, max_length=80)
    gst_percent: Decimal = Field(default=Decimal("18"), ge=0, le=100)
    offcut: Optional[OffcutIn] = None  # cut to size: what is left goes back into stock
    # something recovered from a demolished building: `rate` is the price for `demo_qty`
    # (left out: all of it). Its GST is demo_gst, nothing unless the accountant says so.
    demo_item_id: Optional[UUID] = None
    demo_qty: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=12, decimal_places=3
    )
    demo_gst: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    sale_basis: Optional[Literal["weight", "load", "piece"]] = None
    weight_kg: Optional[Decimal] = Field(
        default=None, gt=0, max_digits=12, decimal_places=3
    )
    weigh_slip: Optional[str] = Field(default=None, max_length=40)

    @field_validator("quantity")
    @classmethod
    def validate_quantity(cls, v):
        if v <= 0:
            raise ValueError("quantity must be greater than zero")
        return v

    @model_validator(mode="after")
    def one_kind_of_line(self):
        kinds = [self.item_id, self.timber_lot_id, self.demo_item_id]
        if sum(k is not None for k in kinds) != 1:
            raise ValueError(
                "a line is a product, timber from a lot, or a recovered item"
            )
        if self.demo_item_id is not None:
            if self.rate is None or self.rate <= 0 or self.quantity != 1:
                raise ValueError("a recovered item needs its price, one line each")
            if self.sale_basis == "weight" and not self.weight_kg:
                raise ValueError("a sale by weight needs the weighbridge weight")
        if self.offcut is not None and self.timber_lot_id is None:
            raise ValueError("only timber has an offcut")
        if self.timber_lot_id is not None:
            if self.unit is None or self.rate is None:
                raise ValueError("timber needs a unit and a rate")
            if self.unit == "kg" and self.timber_qty is None:
                raise ValueError("timber sold by weight needs the kg")
        return self


PayMethod = Literal["cash", "upi", "card", "bank", "cheque"]


class SalePaymentIn(BaseModel):
    """One payment taken on a bill (at the till, or added later)."""

    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    method: PayMethod = "cash"
    reference: Optional[str] = Field(default=None, max_length=80)
    note: Optional[str] = Field(default=None, max_length=200)


class SalePaymentCreate(SalePaymentIn):
    paid_on: Optional[date] = None  # default: today


class SalePaymentVoid(BaseModel):
    """Why a payment is taken off the bill (it stays on record)."""

    reason: str = Field(min_length=1, max_length=300)

    @field_validator("reason")
    @classmethod
    def not_blank(cls, v):
        if not v.strip():
            raise ValueError("reason is required")
        return v.strip()


class SalePaymentResponse(BaseModel):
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


STATE_CODE = r"^(0[1-9]|[12]\d|3[0-8])$"  # GST state codes


class SaleCreate(BaseModel):
    """
    Schema for creating a new sales transaction.
    """

    customer_id: Optional[UUID] = None
    user_id: Optional[UUID] = None
    # a Razorpay payment taken at the counter (POST /online-payments/counter)
    counter_payment_id: Optional[UUID] = None
    client_id: Optional[UUID] = None  # For idempotency
    items: List[SaleItemCreate]
    order_type: str = "in-store"
    # Where it was sold. Left out, the Shop is used when there is exactly one.
    location_id: Optional[UUID] = None
    discount: Decimal = Field(default=Decimal("0.00"), ge=0)
    # GST state code the goods go to. Left out: the buyer's GSTIN, else the shop's state.
    place_of_supply: Optional[str] = Field(default=None, pattern=STATE_CODE)
    payment_method: Optional[str] = None
    payment_status: str = "pending"
    order_status: str = "completed"
    # Given: these are the payments (status and method follow them). Left out: the old
    # way, payment_status "paid" + payment_method = one payment of the whole bill.
    payments: Optional[List[SalePaymentIn]] = None


class SaleItemResponse(BaseModel):
    """
    Data Transfer Object for item details within a sale.
    """

    id: UUID
    item_id: Optional[UUID] = None  # none for a custom piece or other charges
    item_name: Optional[str] = None
    quantity: int
    price_at_sale: Decimal
    gst_percent: Decimal = Decimal("0.00")
    cgst_amount: Decimal = Decimal("0.00")
    sgst_amount: Decimal = Decimal("0.00")
    igst_amount: Optional[Decimal] = Decimal("0.00")
    total_price: Decimal = Decimal("0.00")
    # before GST, already taken off total_price and the tax
    discount: Optional[Decimal] = None
    timber_lot_id: Optional[UUID] = None
    timber_unit: Optional[str] = None
    timber_qty: Optional[Decimal] = None
    timber_charge: Optional[Decimal] = None
    timber_offcut_lot_id: Optional[UUID] = None
    demo_item_id: Optional[UUID] = None
    demo_qty: Optional[Decimal] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class SaleResponse(BaseModel):
    """
    Data Transfer Object for a complete sales transaction.
    """

    id: UUID
    invoice_number: Optional[str] = None
    invoice_date: Optional[datetime] = None
    customer_id: Optional[UUID] = None
    user_id: Optional[UUID] = None
    location_id: Optional[UUID] = None
    order_type: str
    place_of_supply: Optional[str] = None
    sub_total: Decimal
    tax_total: Decimal
    discount: Decimal
    total_amount: Decimal
    payment_status: str
    payment_method: Optional[str] = None
    order_status: str
    created_at: datetime
    updated_at: Optional[datetime] = None
    items: List[SaleItemResponse] = []
    amount_paid: Decimal = Decimal("0.00")
    balance_due: Decimal = Decimal("0.00")
    payments: List[SalePaymentResponse] = []
    returned_total: Decimal = Decimal("0.00")
    returned_quantities: Dict[UUID, int] = {}

    model_config = ConfigDict(from_attributes=True)


class SaleUpdate(BaseModel):
    """Corrections to a bill's customer and payment details. Only the fields sent change."""

    customer_id: Optional[UUID] = None
    payment_status: Optional[Literal["pending", "partial", "paid"]] = None
    payment_method: Optional[str] = Field(default=None, max_length=30)


class SaleCancel(BaseModel):
    """Why a bill is being cancelled (it stays in the bill history)."""

    reason: str = Field(min_length=3, max_length=300)


class ReturnLineIn(BaseModel):
    sale_item_id: UUID
    quantity: int = Field(gt=0)
    offcut: Optional[OffcutIn] = None  # timber that came back cut: what was measured


class EwayIn(BaseModel):
    """What goes with the goods. Spaces and dashes are taken out of the numbers."""

    vehicle_no: Optional[str] = Field(default=None, pattern=r"^[A-Z0-9]{6,12}$")
    distance_km: Optional[int] = Field(default=None, ge=1, le=4000)
    eway_bill_no: Optional[str] = Field(default=None, pattern=r"^\d{12}$")
    to_state: Optional[str] = Field(default=None, pattern=STATE_CODE)

    @field_validator("vehicle_no", "eway_bill_no", mode="before")
    @classmethod
    def tidy(cls, v):
        if isinstance(v, str):
            v = v.replace(" ", "").replace("-", "").upper()
        return v or None


class ReturnCreate(BaseModel):
    """Goods handed back from a bill. restock=False for damaged goods."""

    items: List[ReturnLineIn] = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=300)
    refund_method: Literal["cash", "upi", "card", "bank", "cheque", "store_credit"]
    restock: bool = True

    @field_validator("reason")
    @classmethod
    def not_blank(cls, v):
        if not v.strip():
            raise ValueError("reason is required")
        return v.strip()


class ReturnItemResponse(BaseModel):
    sale_item_id: UUID
    item_name: Optional[str] = None
    quantity: int
    taxable_value: Decimal
    cgst_amount: Decimal
    sgst_amount: Decimal
    igst_amount: Decimal = Decimal("0.00")
    amount: Decimal

    model_config = ConfigDict(from_attributes=True)


class ReturnResponse(BaseModel):
    id: UUID
    credit_note_number: str
    sale_id: UUID
    invoice_number: Optional[str] = None
    reason: str
    refund_method: str
    refund_amount: Decimal
    restocked: bool
    created_at: datetime
    items: List[ReturnItemResponse] = []

    model_config = ConfigDict(from_attributes=True)
