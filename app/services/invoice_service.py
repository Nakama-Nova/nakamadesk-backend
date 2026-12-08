import logging
from datetime import date
from typing import List

from sqlalchemy import desc, text
from sqlalchemy.orm import Session

from app.models.sale import Sale
from app.schemas.invoice import InvoiceItemResponse, InvoiceResponse
from app.services.profit_service import india_today

logger = logging.getLogger(__name__)


def generate_invoice_number(db: Session) -> str:
    """
    Generate the next consecutive bill number for a new sale.

    Format: NTD-YYYY-NNNNN (14 chars, inside the GST 16-char limit).

    The counter row is bumped in the caller's transaction, so a rolled-back
    sale gives its number back (no gaps) and concurrent sales queue on the
    row lock instead of colliding.

    Args:
        db (Session): Database session (the sale's own transaction).

    Returns:
        str: A unique, consecutive invoice identifier.
    """
    current_year = india_today().year
    last_no = db.execute(
        text(
            "INSERT INTO invoice_counters (year, last_no) VALUES (:y, 1) "
            "ON CONFLICT (year) DO UPDATE "
            "SET last_no = invoice_counters.last_no + 1 RETURNING last_no"
        ),
        {"y": current_year},
    ).scalar_one()
    return f"NTD-{current_year}-{last_no:05d}"


def generate_credit_note_number(db: Session, on: date) -> str:
    """
    The next credit note number, CN/26-27/0001, counting from 1 each 1 April.

    Same rules as the bill number: bumped in the caller's transaction (a rolled-back
    return gives its number back, so there are no gaps) and concurrent returns queue on
    the counter row.
    """
    start = on.year if on.month >= 4 else on.year - 1
    n = db.execute(
        text(
            "INSERT INTO credit_note_counters (fy_start, last_no) VALUES (:y, 1) "
            "ON CONFLICT (fy_start) DO UPDATE "
            "SET last_no = credit_note_counters.last_no + 1 RETURNING last_no"
        ),
        {"y": start},
    ).scalar_one()
    return f"CN/{start % 100:02d}-{(start + 1) % 100:02d}/{n:04d}"


def format_invoice_response(sale: Sale) -> InvoiceResponse:
    """
    Map a internal Sale database model to a external InvoiceResponse schema.

    Processes line items and customer information for API consumption.

    Args:
        sale (Sale): The source sale record.

    Returns:
        InvoiceResponse: DTO representation of the invoice.
    """
    invoice_items = []
    for si in sale.items:
        invoice_items.append(
            InvoiceItemResponse(
                item_id=si.item_id,
                item_name=si.item_name or "Unknown Item",
                quantity=si.quantity,
                price_at_sale=si.price_at_sale,
                gst_percent=si.gst_percent,
                cgst_amount=si.cgst_amount,
                sgst_amount=si.sgst_amount,
                igst_amount=si.igst_amount,
                total_price=si.total_price,
                discount=si.discount,
            )
        )

    return InvoiceResponse(
        id=sale.id,
        invoice_number=sale.invoice_number,
        invoice_date=sale.invoice_date,
        total_amount=sale.total_amount,
        customer=sale.customer,
        items=invoice_items,
    )


def get_all_invoices(
    db: Session, limit: int = 50, offset: int = 0
) -> List[InvoiceResponse]:
    """
    Retrieve all sales records that have an associated invoice number.

    Args:
        db (Session): Database session.
        limit (int): Pagination limit.
        offset (int): Pagination offset.

    Returns:
        List[InvoiceResponse]: List of formatted invoice records.
    """
    sales = (
        db.query(Sale)
        .filter(Sale.invoice_number.isnot(None))
        .order_by(desc(Sale.created_at))
        .limit(limit)
        .offset(offset)
        .all()
    )
    invoices = [format_invoice_response(sale) for sale in sales]
    return invoices


def get_invoice_by_number(db: Session, invoice_number: str) -> InvoiceResponse:
    """
    Search for and retrieve a specific invoice by its unique number.

    Args:
        db (Session): Database session.
        invoice_number (str): The unique invoice identifier.

    Returns:
        InvoiceResponse: The requested invoice, or None if not found.
    """
    sale = db.query(Sale).filter(Sale.invoice_number == invoice_number).first()
    if not sale:
        return None
    return format_invoice_response(sale)
