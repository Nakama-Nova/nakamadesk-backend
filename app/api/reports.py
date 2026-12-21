from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.demo_partners import share_of_partners
from app.db.deps import get_db, get_uow
from app.iam.service import require
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.money import ProfitReport
from app.schemas.report import (
    ComparisonResponse,
    CustomerInsightResponse,
    GSTSummaryResponse,
    InventoryReportResponse,
    ProductEarningResponse,
    ProfitLossResponse,
    SalesReportResponse,
    StockCoverResponse,
    TopProductResponse,
)
from app.services import (
    analytics_service,
    business_service,
    insight_service,
    profit_service,
)

router = APIRouter(prefix="/reports", tags=["Reports"])

ROWS = Query(20, ge=1, le=500)


def _period(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
):
    if start_date and (end_date or profit_service.india_today()) < start_date:
        raise HTTPException(422, "The period ends before it starts.")
    return start_date, end_date


@router.get("/sales", response_model=SalesReportResponse)
def get_sales_report(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve a comprehensive sales report for a specific date range.

    RBAC: Restricted to OWNER and MANAGER roles.

    Args:
        start_date (Optional[date]): Start date for the report.
        end_date (Optional[date]): End date for the report.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        SalesReportResponse: Aggregated sales analytics.
    """
    return analytics_service.get_sales_analytics(uow, start_date, end_date)


@router.get("/top-products", response_model=List[TopProductResponse])
def get_top_products_report(
    limit: int = Query(10, ge=1, le=500),
    period: tuple = Depends(_period),
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve a report of top-selling products.

    RBAC: Restricted to OWNER and MANAGER roles.

    Args:
        limit (int): Number of top products to return.
        period (tuple): Optional start_date and end_date; all time when left out.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        List[TopProductResponse]: List of top-selling products and their performance.
    """
    return analytics_service.get_top_products(uow, limit, *period)


@router.get("/compare", response_model=ComparisonResponse)
def compare_periods(
    period: tuple = Depends(_period),
    _: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """A period (this month so far, unless given) against the same number of days before it."""
    return insight_service.compare(uow, *period)


@router.get("/product-earnings", response_model=List[ProductEarningResponse])
def product_earnings(
    limit: int = ROWS,
    period: tuple = Depends(_period),
    _: User = Depends(require("reports:report:read")),
    db: Session = Depends(get_db),
):
    """What each product brought in, cost and earned, the biggest earner first."""
    return insight_service.product_earnings(db, *period, limit)


@router.get("/customers", response_model=CustomerInsightResponse)
def customer_value(
    quiet_days: int = Query(90, ge=1, le=3650),
    limit: int = ROWS,
    period: tuple = Depends(_period),
    _: User = Depends(require("reports:report:read")),
    db: Session = Depends(get_db),
):
    """Who spends the most, and which past buyers have not been back."""
    return insight_service.customers(db, *period, quiet_days, limit)


@router.get("/stock-cover", response_model=List[StockCoverResponse])
def stock_cover(
    window_days: int = Query(90, ge=7, le=730),
    limit: int = ROWS,
    _: User = Depends(require("reports:report:read")),
    db: Session = Depends(get_db),
):
    """How many days each selling product's free stock will last, soonest to run out first."""
    return insight_service.stock_cover(db, window_days, limit)


@router.get("/inventory", response_model=List[InventoryReportResponse])
def get_inventory_report(
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve a complete inventory status report.

    RBAC: Restricted to OWNER and MANAGER roles.

    Args:
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        List[InventoryReportResponse]: Current status of all items in inventory.
    """
    return analytics_service.get_inventory_report(uow)


@router.get("/profit-loss", response_model=ProfitLossResponse)
def get_profit_loss_analytics(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve Profit and Loss (P&L) analytics for a specific date range.

    RBAC: Restricted to OWNER and MANAGER roles.

    Args:
        start_date (Optional[date]): Start date for the analysis.
        end_date (Optional[date]): End date for the analysis.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        ProfitLossResponse: P&L summary and breakdown.
    """
    return analytics_service.get_profit_loss(uow, start_date, end_date)


@router.get("/profit", response_model=ProfitReport)
def get_real_profit(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    current_user: User = Depends(require("reports:report:read")),
    db: Session = Depends(get_db),
):
    """
    Real profit: sales billed minus raw-material purchases, wages paid and
    expenses, month by month. RBAC: OWNER and MANAGER.
    """
    report = profit_service.profit_report(db, start_date, end_date)
    return {**report, "partners_share": share_of_partners(db)}


@router.get("/business-lines")
def business_lines(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require("reports:report:read")),
):
    """Money in, money out and the result for the shop, the timber depot and demolition."""
    return business_service.report(db, start_date, end_date)


@router.get("/gst-summary", response_model=GSTSummaryResponse)
def get_gst_summary_report(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve a GST summary report for a specific date range.

    RBAC: Restricted to OWNER and MANAGER roles.

    Args:
        start_date (Optional[date]): Start date for the summary.
        end_date (Optional[date]): End date for the summary.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        GSTSummaryResponse: Aggregated GST data.
    """
    return analytics_service.get_gst_summary(uow, start_date, end_date)


@router.get("/export/sales")
def export_sales_excel(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Export sales data to an Excel file for a specific date range.

    RBAC: Restricted to OWNER and MANAGER roles.

    Args:
        start_date (Optional[date]): Start date for the export.
        end_date (Optional[date]): End date for the export.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        StreamingResponse: Excel file binary stream.
    """
    excel_file = analytics_service.export_sales_to_excel(uow, start_date, end_date)
    headers = {"Content-Disposition": 'attachment; filename="sales_report.xlsx"'}
    return StreamingResponse(
        excel_file,
        headers=headers,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.get("/gstr1")
def get_gstr1_report(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    format: str = Query("json", pattern="^(json|csv)$"),
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Export GSTR-1 outward supplies (B2B, B2C, HSN summary) as JSON or CSV."""
    if format == "csv":
        from fastapi.responses import Response

        csv_text = analytics_service.gstr1_csv(uow, start_date, end_date)
        return Response(
            content=csv_text,
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="gstr1.csv"'},
        )
    return analytics_service.get_gstr1(uow, start_date, end_date)


@router.get("/gstr3b")
def get_gstr3b_report(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    format: str = Query("json", pattern="^(json|csv)$"),
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Export GSTR-3B Table 3.1 summary as JSON or CSV."""
    if format == "csv":
        from fastapi.responses import Response

        csv_text = analytics_service.gstr3b_csv(uow, start_date, end_date)
        return Response(
            content=csv_text,
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="gstr3b.csv"'},
        )
    return analytics_service.get_gstr3b(uow, start_date, end_date)


@router.get("/ageing")
def get_ageing_report(
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Customer and supplier ageing buckets (0-30, 31-60, 61-90, 90+ days)."""
    return analytics_service.get_ageing(uow)


@router.get("/care-reminders")
def get_care_reminders_report(
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Delivered orders hitting the 6-month or 1-year wood-care follow-up window."""
    return analytics_service.get_care_reminders(uow)


@router.get("/partners")
def get_partners_report(
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Aggregate orders and estimated commissions by architect / interior / temple-trust partner."""
    from decimal import Decimal

    from app.models.order import Order

    orders = (
        uow.session.query(Order)
        .filter(Order.partner_name.isnot(None), Order.status != "cancelled")
        .all()
    )
    by_partner = {}
    for o in orders:
        name = (o.partner_name or "").strip()
        if not name:
            continue
        base = Decimal(
            o.final_amount if (o.final_amount or 0) > 0 else o.estimated_amount or 0
        )
        pct = Decimal(o.partner_commission_pct or 0)
        comm = (base * pct / Decimal("100")).quantize(Decimal("0.01"))
        entry = by_partner.setdefault(
            name,
            {
                "partner_name": name,
                "orders_count": 0,
                "total_revenue": Decimal("0.00"),
                "estimated_commission": Decimal("0.00"),
            },
        )
        entry["orders_count"] += 1
        entry["total_revenue"] += base
        entry["estimated_commission"] += comm

    rows = sorted(by_partner.values(), key=lambda r: r["total_revenue"], reverse=True)
    return [
        {
            "partner_name": r["partner_name"],
            "orders_count": r["orders_count"],
            "total_revenue": float(r["total_revenue"]),
            "estimated_commission": float(r["estimated_commission"]),
        }
        for r in rows
    ]


@router.get("/owner-digest/preview")
def preview_owner_digest(
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Preview today's 9:00 PM owner summary message."""
    from app.services.owner_digest_service import build_owner_digest_text

    return {"message": build_owner_digest_text(uow.session)}


@router.post("/owner-digest/send")
def send_owner_digest(
    current_user: User = Depends(require("reports:report:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Send today's owner summary to the shop's configured WhatsApp number."""
    from app.services.owner_digest_service import send_owner_whatsapp_digest

    return send_owner_whatsapp_digest(uow.session)
