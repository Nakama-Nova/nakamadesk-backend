from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import List, Optional

import pandas as pd
from openpyxl.drawing.image import Image
from openpyxl.styles import Font
from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.models.item import Item
from app.models.sale import Sale
from app.models.sale_item import SaleItem
from app.models.sale_return import SaleReturn, SaleReturnItem
from app.repositories.base import AbstractUnitOfWork
from app.schemas.report import (
    GSTSummaryResponse,
    InventoryReportResponse,
    ProfitLossResponse,
    SalesReportResponse,
    TopProductResponse,
)
from app.services import brand
from app.services.letter_service import get_profile
from app.services.profit_service import IST_AHEAD, _in_range


def _counted():
    """A cancelled bill is out of every sales report."""
    return func.coalesce(Sale.order_status, "completed") != "cancelled"


def _dated(query, column, start_date, end_date):
    """Keep the rows whose UTC stamp falls on these days in India."""
    return _in_range(query, column + IST_AHEAD, start_date, end_date)


def _credit_notes(uow, start_date, end_date):
    """(refunded, cgst, sgst, igst) on credit notes dated in the range, for bills still counted.
    A credit note reduces revenue and GST of the month it is dated."""
    query = (
        uow.session.query(
            func.coalesce(func.sum(SaleReturnItem.amount), 0),
            func.coalesce(func.sum(SaleReturnItem.cgst_amount), 0),
            func.coalesce(func.sum(SaleReturnItem.sgst_amount), 0),
            func.coalesce(func.sum(SaleReturnItem.igst_amount), 0),
        )
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .filter(_counted())
    )
    query = _dated(query, SaleReturn.created_at, start_date, end_date)
    return tuple(Decimal(str(v)) for v in query.one())


def get_sales_analytics(
    uow: AbstractUnitOfWork,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> SalesReportResponse:
    """
    Calculate high-level sales metrics for a given date range.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        start_date (Optional[date]): Filter from this date inclusive.
        end_date (Optional[date]): Filter to this date inclusive.

    Returns:
        SalesReportResponse: Aggregated metrics including total orders, revenue, and tax.
    """
    query = uow.session.query(
        func.count(Sale.id).label("total_orders"),
        func.sum(Sale.total_amount).label("total_revenue"),
        func.sum(Sale.tax_total).label("total_tax"),
        func.sum(Sale.discount).label("total_discount"),
    ).filter(_counted())

    query = _dated(query, Sale.created_at, start_date, end_date)

    result = query.first()

    revenue = Decimal(str(result.total_revenue or 0))
    tax = Decimal(str(result.total_tax or 0))
    discount = Decimal(str(result.total_discount or 0))
    refunded, cgst_back, sgst_back, igst_back = _credit_notes(uow, start_date, end_date)
    revenue -= refunded
    tax -= cgst_back + sgst_back + igst_back

    return SalesReportResponse(
        total_sales=revenue,
        total_orders=result.total_orders or 0,
        total_revenue=revenue,
        total_tax=tax,
        total_discount=discount,
    )


def get_top_products(
    uow: AbstractUnitOfWork,
    limit: int = 10,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> List[TopProductResponse]:
    """
    Retrieve a list of the most popular products based on quantity sold.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        limit (int): Maximum number of top products to return.
        start_date (Optional[date]): Count sales from this day inclusive.
        end_date (Optional[date]): Count sales to this day inclusive.

    Returns:
        List[TopProductResponse]: Ranked list of products with sales quantity and revenue.
    """
    query = (
        uow.session.query(
            Item.id,
            Item.name,
            Item.sku,
            func.sum(SaleItem.quantity).label("quantity_sold"),
            func.sum(SaleItem.total_price).label("revenue"),
        )
        .join(SaleItem, Item.id == SaleItem.item_id)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(_counted())
    )
    results = (
        _dated(query, Sale.created_at, start_date, end_date)
        .group_by(Item.id)
        .order_by(func.sum(SaleItem.quantity).desc())
        .limit(limit)
        .all()
    )

    return [
        TopProductResponse(
            item_id=r.id,
            name=r.name,
            sku=r.sku,
            quantity_sold=int(r.quantity_sold or 0),
            revenue=Decimal(str(r.revenue or 0)),
        )
        for r in results
    ]


def get_inventory_report(uow: AbstractUnitOfWork) -> List[InventoryReportResponse]:
    """
    Generate a report detailing current stock levels for all inventory items.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.

    Returns:
        List[InventoryReportResponse]: Current stock status, including low-stock alerts.
    """
    items = uow.session.query(
        Item.id, Item.name, Item.sku, Item.current_stock, Item.min_stock
    ).all()
    return [
        InventoryReportResponse(
            item_id=item.id,
            name=item.name,
            sku=item.sku,
            current_stock=int(item.current_stock or 0),
            min_stock=int(item.min_stock or 0),
            is_low_stock=(item.current_stock or 0) <= (item.min_stock or 0),
        )
        for item in items
    ]


def get_profit_loss(
    uow: AbstractUnitOfWork,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> ProfitLossResponse:
    """
    Perform a Profit and Loss analysis for a specific timeframe.

    Calculates revenue from sales and estimates cost based on item production costs.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        start_date (Optional[date]): Analysis start date.
        end_date (Optional[date]): Analysis end date.

    Returns:
        ProfitLossResponse: P&L summary including margin and performance alerts.
    """
    # 1. Get Revenue (Total Sales)
    rev_query = (
        uow.session.query(func.sum(SaleItem.total_price)).join(Sale).filter(_counted())
    )
    rev_query = _dated(rev_query, Sale.created_at, start_date, end_date)

    total_rev = rev_query.scalar() or 0.0

    # 2. Get Total Production Cost (Sum of individual item production_cost * quantity sold)
    cost_query = uow.session.query(
        func.sum(SaleItem.quantity * Item.production_cost)
    ).join(Item, SaleItem.item_id == Item.id)
    cost_query = cost_query.join(Sale, SaleItem.sale_id == Sale.id).filter(_counted())
    cost_query = _dated(cost_query, Sale.created_at, start_date, end_date)

    total_cost = cost_query.scalar() or 0.0

    revenue = Decimal(str(total_rev))
    cost = Decimal(str(total_cost))
    net_profit = revenue - cost

    margin_pct = (
        (net_profit / revenue * 100).quantize(Decimal("0.01"))
        if revenue > 0
        else Decimal("0.00")
    )

    return ProfitLossResponse(
        total_revenue=revenue,
        total_cost=cost,
        net_profit=net_profit,
        profit_margin_pct=margin_pct,
        alert_flag=margin_pct < Decimal("10") if revenue > 0 else False,
    )


def get_gst_summary(
    uow: AbstractUnitOfWork,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> GSTSummaryResponse:
    """
    Summarize GST (Goods and Services Tax) data for a given period.

    Breakdown includes CGST, SGST, and total taxable value.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        start_date (Optional[date]): Summary start date.
        end_date (Optional[date]): Summary end date.

    Returns:
        GSTSummaryResponse: Aggregated tax data for reporting.
    """
    query = uow.session.query(
        func.sum(SaleItem.total_price).label("gross"),
        func.sum(SaleItem.cgst_amount).label("cgst"),
        func.sum(SaleItem.sgst_amount).label("sgst"),
        func.sum(SaleItem.igst_amount).label("igst"),
    )

    query = query.join(Sale).filter(_counted())
    query = _dated(query, Sale.created_at, start_date, end_date)

    res = query.first()

    refunded, cgst_back, sgst_back, igst_back = _credit_notes(uow, start_date, end_date)
    gross = Decimal(str(res.gross or 0)) - refunded
    cgst = Decimal(str(res.cgst or 0)) - cgst_back
    sgst = Decimal(str(res.sgst or 0)) - sgst_back
    igst = Decimal(str(res.igst or 0)) - igst_back

    total_tax = cgst + sgst + igst
    taxable_value = gross - total_tax

    return GSTSummaryResponse(
        taxable_value=taxable_value,
        cgst_total=cgst,
        sgst_total=sgst,
        igst_total=igst,
        total_tax=total_tax,
    )


SHEET_HEAD = 7  # rows above the table taken by the letterhead


def _sheet_letterhead(sheet, head) -> None:
    logo = Image(brand.LOGO_PATH)
    logo.height, logo.width = 110, round(110 * brand.LOGO_RATIO)
    sheet.add_image(logo, "A1")
    lines = [head["name"], head.get("tagline"), *brand.contact_lines(head)]
    for row, line in enumerate((x for x in lines if x), 1):
        cell = sheet.cell(row=row, column=2, value=line)
        cell.font = Font(bold=row == 1, size=16 if row == 1 else 10, color="5A2A06")
        cell.data_type = "s"  # typed by the owner: never a formula
    for column, width in zip("ABCDEFGH", (20, 14, 24, 16, 12, 12, 12, 16), strict=True):
        sheet.column_dimensions[column].width = width


def export_sales_to_excel(
    uow: AbstractUnitOfWork,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> BytesIO:
    """
    Export detailed sales records to an Excel spreadsheet.

    Args:
        uow (AbstractUnitOfWork): Unit of Work for database access.
        start_date (Optional[date]): Export start date.
        end_date (Optional[date]): Export end date.

    Returns:
        BytesIO: In-memory Excel file stream.
    """
    query = (
        uow.session.query(Sale).options(joinedload(Sale.customer)).filter(_counted())
    )
    query = _dated(query, Sale.created_at, start_date, end_date)

    sales = query.all()

    data = []
    for s in sales:
        igst = sum((x.igst_amount or Decimal(0) for x in s.items), Decimal(0))
        half = (s.tax_total - igst) / 2
        data.append(
            {
                "Invoice No": s.invoice_number,
                "Date": (s.created_at + IST_AHEAD).strftime("%Y-%m-%d"),
                "Customer": s.customer.name if s.customer else "Walk-in",
                "Taxable Value": float(s.total_amount - s.tax_total),
                "CGST": float(half),
                "SGST": float(half),
                "IGST": float(igst),
                "Total Amount": float(s.total_amount),
            }
        )

    # named columns, so a period with no sales still has its headings under the letterhead
    columns = [
        "Invoice No",
        "Date",
        "Customer",
        "Taxable Value",
        "CGST",
        "SGST",
        "IGST",
        "Total Amount",
    ]
    df = pd.DataFrame(data, columns=columns)
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Sales Report", startrow=SHEET_HEAD)
        _sheet_letterhead(writer.sheets["Sales Report"], get_profile(uow.session))

    output.seek(0)
    return output
