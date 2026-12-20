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


def get_gstr1(
    uow: AbstractUnitOfWork,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict:
    """GSTR-1 outward supplies breakdown: B2B (with buyer GSTIN), B2C, and HSN summary."""
    query = (
        uow.session.query(Sale)
        .options(
            joinedload(Sale.customer),
            joinedload(Sale.items).joinedload(SaleItem.item),
        )
        .filter(_counted())
    )
    query = _dated(query, Sale.created_at, start_date, end_date)
    sales = query.order_by(Sale.created_at.asc()).all()

    b2b = []
    b2c_buckets: dict[tuple[str, str], dict] = {}
    hsn_buckets: dict[str, dict] = {}

    for sale in sales:
        cgst = sum((Decimal(str(x.cgst_amount or 0)) for x in sale.items), Decimal("0"))
        sgst = sum((Decimal(str(x.sgst_amount or 0)) for x in sale.items), Decimal("0"))
        igst = sum((Decimal(str(x.igst_amount or 0)) for x in sale.items), Decimal("0"))
        total = Decimal(str(sale.total_amount or 0))
        taxable = total - cgst - sgst - igst
        pos = sale.place_of_supply or ""
        cust_gstin = (
            (sale.customer.gstin or "").strip().upper() if sale.customer else ""
        )

        if cust_gstin:
            b2b.append(
                {
                    "invoice_number": sale.invoice_number,
                    "date": sale.created_at.date().isoformat(),
                    "customer_name": sale.customer.name if sale.customer else "",
                    "customer_gstin": cust_gstin,
                    "place_of_supply": pos,
                    "taxable_value": float(taxable),
                    "cgst": float(cgst),
                    "sgst": float(sgst),
                    "igst": float(igst),
                    "total": float(total),
                }
            )
        else:
            key = (pos, "B2C")
            row = b2c_buckets.setdefault(
                key,
                {
                    "place_of_supply": pos,
                    "invoices": 0,
                    "taxable_value": Decimal("0"),
                    "cgst": Decimal("0"),
                    "sgst": Decimal("0"),
                    "igst": Decimal("0"),
                    "total": Decimal("0"),
                },
            )
            row["invoices"] += 1
            row["taxable_value"] += taxable
            row["cgst"] += cgst
            row["sgst"] += sgst
            row["igst"] += igst
            row["total"] += total

        for item in sale.items:
            hsn = (item.item.hsn_code if item.item else None) or "UNSPECIFIED"
            l_cgst = Decimal(str(item.cgst_amount or 0))
            l_sgst = Decimal(str(item.sgst_amount or 0))
            l_igst = Decimal(str(item.igst_amount or 0))
            l_total = Decimal(str(item.total_price or 0))
            l_taxable = l_total - l_cgst - l_sgst - l_igst
            hb = hsn_buckets.setdefault(
                hsn,
                {
                    "hsn_code": hsn,
                    "quantity": 0,
                    "taxable_value": Decimal("0"),
                    "cgst": Decimal("0"),
                    "sgst": Decimal("0"),
                    "igst": Decimal("0"),
                    "total": Decimal("0"),
                },
            )
            hb["quantity"] += int(item.quantity or 0)
            hb["taxable_value"] += l_taxable
            hb["cgst"] += l_cgst
            hb["sgst"] += l_sgst
            hb["igst"] += l_igst
            hb["total"] += l_total

    b2c = [
        {
            "place_of_supply": v["place_of_supply"],
            "invoices": v["invoices"],
            "taxable_value": float(v["taxable_value"]),
            "cgst": float(v["cgst"]),
            "sgst": float(v["sgst"]),
            "igst": float(v["igst"]),
            "total": float(v["total"]),
        }
        for v in sorted(b2c_buckets.values(), key=lambda r: r["place_of_supply"])
    ]
    hsn = [
        {
            "hsn_code": v["hsn_code"],
            "quantity": v["quantity"],
            "taxable_value": float(v["taxable_value"]),
            "cgst": float(v["cgst"]),
            "sgst": float(v["sgst"]),
            "igst": float(v["igst"]),
            "total": float(v["total"]),
        }
        for v in sorted(hsn_buckets.values(), key=lambda r: r["hsn_code"])
    ]
    return {"b2b": b2b, "b2c": b2c, "hsn": hsn}


def get_gstr3b(
    uow: AbstractUnitOfWork,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict:
    """GSTR-3B Table 3.1 summary (net of credit notes)."""
    summary = get_gst_summary(uow, start_date, end_date)
    return {
        "outward_taxable_supplies": {
            "taxable_value": float(summary.taxable_value),
            "igst": float(summary.igst_total),
            "cgst": float(summary.cgst_total),
            "sgst": float(summary.sgst_total),
            "total_tax": float(summary.total_tax),
        }
    }


def gstr1_csv(
    uow: AbstractUnitOfWork,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> str:
    import csv
    import io

    data = get_gstr1(uow, start_date, end_date)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["GSTR-1 B2B Invoices"])
    w.writerow(
        [
            "Invoice No",
            "Date",
            "Buyer Name",
            "Buyer GSTIN",
            "Place of Supply",
            "Taxable Value",
            "CGST",
            "SGST",
            "IGST",
            "Total",
        ]
    )
    for r in data["b2b"]:
        w.writerow(
            [
                r["invoice_number"],
                r["date"],
                r["customer_name"],
                r["customer_gstin"],
                r["place_of_supply"],
                f"{r['taxable_value']:.2f}",
                f"{r['cgst']:.2f}",
                f"{r['sgst']:.2f}",
                f"{r['igst']:.2f}",
                f"{r['total']:.2f}",
            ]
        )
    w.writerow([])
    w.writerow(["GSTR-1 B2C Summary"])
    w.writerow(
        [
            "Place of Supply",
            "Invoices",
            "Taxable Value",
            "CGST",
            "SGST",
            "IGST",
            "Total",
        ]
    )
    for r in data["b2c"]:
        w.writerow(
            [
                r["place_of_supply"],
                r["invoices"],
                f"{r['taxable_value']:.2f}",
                f"{r['cgst']:.2f}",
                f"{r['sgst']:.2f}",
                f"{r['igst']:.2f}",
                f"{r['total']:.2f}",
            ]
        )
    w.writerow([])
    w.writerow(["GSTR-1 HSN Summary"])
    w.writerow(
        ["HSN Code", "Quantity", "Taxable Value", "CGST", "SGST", "IGST", "Total"]
    )
    for r in data["hsn"]:
        w.writerow(
            [
                r["hsn_code"],
                r["quantity"],
                f"{r['taxable_value']:.2f}",
                f"{r['cgst']:.2f}",
                f"{r['sgst']:.2f}",
                f"{r['igst']:.2f}",
                f"{r['total']:.2f}",
            ]
        )
    return buf.getvalue()


def gstr3b_csv(
    uow: AbstractUnitOfWork,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> str:
    import csv
    import io

    s = get_gstr3b(uow, start_date, end_date)["outward_taxable_supplies"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        ["GSTR-3B Table 3.1", "Taxable Value", "IGST", "CGST", "SGST", "Total Tax"]
    )
    w.writerow(
        [
            "Outward taxable supplies (net of credit notes)",
            f"{s['taxable_value']:.2f}",
            f"{s['igst']:.2f}",
            f"{s['cgst']:.2f}",
            f"{s['sgst']:.2f}",
            f"{s['total_tax']:.2f}",
        ]
    )
    return buf.getvalue()


def _bucket(days: int) -> str:
    if days <= 30:
        return "0_30"
    if days <= 60:
        return "31_60"
    if days <= 90:
        return "61_90"
    return "90_plus"


def get_ageing(uow: AbstractUnitOfWork) -> dict:
    """Who owes whom: customer order balances and unpaid supplier purchases by age."""
    from app.models.order import Order
    from app.models.purchase import Purchase
    from app.services import supplier_payment_service
    from app.services.profit_service import india_today

    today = india_today()
    buckets = ("0_30", "31_60", "61_90", "90_plus")
    cust_totals = {b: Decimal("0") for b in buckets}
    sup_totals = {b: Decimal("0") for b in buckets}

    cust_rows = []
    orders = (
        uow.session.query(Order)
        .options(joinedload(Order.customer))
        .filter(Order.status != "cancelled")
        .all()
    )
    for o in orders:
        base = Decimal(str(o.final_amount or 0)) or Decimal(
            str(o.estimated_amount or 0)
        )
        due = max(Decimal("0.00"), base - Decimal(str(o.advance_paid or 0)))
        if due <= 0:
            continue
        days = max(0, (today - o.order_date.date()).days) if o.order_date else 0
        b = _bucket(days)
        cust_totals[b] += due
        cust_rows.append(
            {
                "reference": o.order_number,
                "name": o.customer.name if o.customer else "Walk-in customer",
                "phone": o.customer.phone if o.customer else None,
                "days": days,
                "bucket": b,
                "due": float(due),
            }
        )

    sup_rows = []
    purchases = (
        uow.session.query(Purchase)
        .options(joinedload(Purchase.supplier), joinedload(Purchase.payments))
        .filter(Purchase.status != "cancelled")
        .all()
    )
    for p in purchases:
        due = supplier_payment_service.balance(p)
        if due <= 0:
            continue
        days = max(0, (today - p.purchase_date.date()).days) if p.purchase_date else 0
        b = _bucket(days)
        sup_totals[b] += due
        sup_rows.append(
            {
                "reference": p.invoice_number or str(p.id)[:8],
                "name": p.supplier.name if p.supplier else "Supplier",
                "phone": p.supplier.phone if p.supplier else None,
                "days": days,
                "bucket": b,
                "due": float(due),
            }
        )

    cust_rows.sort(key=lambda r: (-r["days"], -r["due"]))
    sup_rows.sort(key=lambda r: (-r["days"], -r["due"]))
    return {
        "customers": {
            "total": float(sum(cust_totals.values())),
            "buckets": {k: float(v) for k, v in cust_totals.items()},
            "rows": cust_rows[:100],
        },
        "suppliers": {
            "total": float(sum(sup_totals.values())),
            "buckets": {k: float(v) for k, v in sup_totals.items()},
            "rows": sup_rows[:100],
        },
    }


def get_care_reminders(uow: AbstractUnitOfWork) -> list[dict]:
    """Past buyers whose delivered orders hit the 6-month or 1-year wood-care window."""
    from app.models.order import Order
    from app.services.profit_service import india_today

    today = india_today()
    orders = (
        uow.session.query(Order)
        .options(joinedload(Order.customer))
        .filter(Order.status == "delivered", Order.delivered_at.isnot(None))
        .all()
    )
    out = []
    for o in orders:
        if not o.customer or not o.customer.phone:
            continue
        days = (today - o.delivered_at.date()).days
        if 170 <= days <= 195:
            milestone = "6_months"
            msg = (
                f"Namaste {o.customer.name}, it has been 6 months since your order "
                f"{o.order_number} from Vriksha Studios. Wipe with a dry soft cloth and "
                "apply natural beeswax/teak oil if needed. Reply if you'd like a polish checkup!"
            )
        elif 350 <= days <= 380:
            milestone = "1_year"
            msg = (
                f"Namaste {o.customer.name}, happy 1 year with your Vriksha Studios piece "
                f"({o.order_number})! Would you like our artisans to schedule an annual polish or inspection?"
            )
        else:
            continue
        out.append(
            {
                "order_number": o.order_number,
                "customer_name": o.customer.name,
                "phone": o.customer.phone,
                "delivered_on": o.delivered_at.date().isoformat(),
                "days_ago": days,
                "milestone": milestone,
                "message": msg,
            }
        )
    out.sort(key=lambda r: r["days_ago"])
    return out
