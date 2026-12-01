from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Money = Decimal


class OpenTill(BaseModel):
    plant_unit_id: UUID
    opening_float: Money = Field(
        default=Decimal("0"), ge=0, max_digits=12, decimal_places=2
    )


class CashIn(BaseModel):
    kind: Literal["pay_in", "pay_out"]
    amount: Money = Field(gt=0, max_digits=12, decimal_places=2)
    reason: str = Field(min_length=3, max_length=200)


class CloseTill(BaseModel):
    counted_cash: Money = Field(ge=0, max_digits=12, decimal_places=2)
    # optional note count by denomination ({"500": 3}); when given it must add up
    count_breakdown: Optional[Dict[str, int]] = None
    note: Optional[str] = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def breakdown_adds_up(self):
        if self.count_breakdown is not None:
            try:
                total = sum(Decimal(k) * v for k, v in self.count_breakdown.items())
            except Exception:
                raise ValueError(
                    "denominations must be numbers like 500 or 0.5"
                ) from None
            if any(v < 0 for v in self.count_breakdown.values()):
                raise ValueError("a count cannot be negative")
            if total != self.counted_cash:
                raise ValueError(
                    f"the notes and coins add up to {total}, not {self.counted_cash}"
                )
        return self


class ByMethod(BaseModel):
    method: str
    received: Money
    refunded: Money
    net: Money
    count: int


class Report(BaseModel):
    """The X-report while open, the Z-report once closed (same figures, frozen at close)."""

    sales_count: int
    sales_total: Money
    discount_total: Money
    tax_total: Money
    by_method: List[ByMethod]
    cash_received: Money
    cash_refunded: Money
    pay_in: Money
    pay_out: Money
    opening_float: Money
    expected_cash: Money
    # bills cancelled in the window that had money taken: the drawer may owe a refund
    cancelled_with_payments: Money


class CashOut(BaseModel):
    id: UUID
    kind: str
    amount: Money
    reason: str
    created_by: UUID
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class SessionOut(BaseModel):
    id: UUID
    plant_unit_id: UUID
    status: str
    opened_by: UUID
    opened_at: datetime
    opening_float: Money
    closed_by: Optional[UUID] = None
    closed_at: Optional[datetime] = None
    counted_cash: Optional[Money] = None
    expected_cash: Optional[Money] = None
    variance: Optional[Money] = None
    count_breakdown: Optional[Dict[str, int]] = None
    close_note: Optional[str] = None
    report: Optional[Report] = (
        None  # the live X-report while open, the frozen Z-report once closed
    )
    movements: List[CashOut] = []
    model_config = ConfigDict(from_attributes=True)
