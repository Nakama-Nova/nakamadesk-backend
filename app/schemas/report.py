from datetime import date
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from pydantic import BaseModel


class SalesReportResponse(BaseModel):
    """
    Schema for aggregated sales performance metrics.
    """

    total_sales: Decimal
    total_orders: int
    total_revenue: Decimal
    total_tax: Decimal
    total_discount: Decimal


class TopProductResponse(BaseModel):
    """
    Schema for individual product performance within a report.
    """

    item_id: UUID
    name: str
    sku: str
    quantity_sold: int
    revenue: Decimal


class InventoryReportResponse(BaseModel):
    """
    Schema for stock level status and replenishment alerts.
    """

    item_id: UUID
    name: str
    sku: str
    current_stock: int
    min_stock: int
    is_low_stock: bool


class ProfitLossResponse(BaseModel):
    """
    Schema for overall financial health and margin analysis.
    """

    total_revenue: Decimal
    total_cost: Decimal
    net_profit: Decimal
    profit_margin_pct: Decimal
    alert_flag: bool = False


class GSTSummaryResponse(BaseModel):
    """
    Schema for tax liability summaries across different GST categories.
    """

    taxable_value: Decimal
    cgst_total: Decimal
    sgst_total: Decimal
    igst_total: Decimal
    total_tax: Decimal


class PeriodFigures(BaseModel):
    revenue: Decimal
    orders: int
    average_bill: Decimal
    discount: Decimal


class PeriodChange(BaseModel):
    """Percentage change; empty where the earlier figure was zero."""

    revenue: Optional[Decimal]
    orders: Optional[Decimal]
    average_bill: Optional[Decimal]
    discount: Optional[Decimal]


class ComparisonResponse(BaseModel):
    start_date: date
    end_date: date
    previous_start: date
    previous_end: date
    current: PeriodFigures
    previous: PeriodFigures
    change_pct: PeriodChange


class ProductEarningResponse(BaseModel):
    """Money before tax. Cost and what was earned are empty for a product with no cost."""

    item_id: UUID
    name: str
    sku: str
    quantity_sold: int
    revenue: Decimal
    cost: Optional[Decimal]
    earned: Optional[Decimal]
    margin_pct: Optional[Decimal]


class CustomerValue(BaseModel):
    customer_id: UUID
    name: str
    phone: Optional[str]
    bills: int
    spent: Decimal
    last_bill_on: Optional[date]
    days_since_last: Optional[int]


class WalkInTotal(BaseModel):
    bills: int
    spent: Decimal


class CustomerInsightResponse(BaseModel):
    quiet_days: int
    top: List[CustomerValue]
    quiet: List[CustomerValue]
    walk_in: WalkInTotal


class StockCoverResponse(BaseModel):
    item_id: UUID
    name: str
    sku: str
    free_stock: int
    sold_in_window: int
    per_day: Decimal
    days_left: int
