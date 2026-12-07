import io
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import object_session

from app.models.order import Order
from app.models.sale import Sale
from app.services import gst
from app.services.profit_service import IST_AHEAD


def _india_date(stamp: datetime) -> str:
    """Bills are stamped in UTC; the paper shows the day in India."""
    if stamp.tzinfo:  # credit notes come back in the database session's zone
        stamp = stamp.astimezone(timezone.utc)
    return (stamp + IST_AHEAD).strftime("%Y-%m-%d")


def render_invoice_pdf(sale: Sale) -> bytes:
    """
    Draw the PDF bill for a completed sale and return it.

    Drawn in memory and never written to disk, so it works wherever the server runs
    (a serverless disk is read-only) and two people printing at once cannot clash.

    Args:
        sale (Sale): The sale model instance containing transaction data and items.

    Returns:
        bytes: The PDF document.
    """
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    styles = getSampleStyleSheet()
    elements = []

    # --- Header ---
    title_style = ParagraphStyle(
        "MainTitle",
        parent=styles["Heading1"],
        alignment=1,
        spaceAfter=20,  # Center
    )
    elements.append(Paragraph("Vriksha Furnitures", title_style))

    # --- Invoice Info ---
    # A shop that is not GST-registered charges no tax (tax_total == 0), so the
    # document is a plain "Bill" with no CGST/SGST columns. Once items carry a
    # GST rate, the same code prints the full tax invoice.
    has_tax = bool(sale.tax_total)
    doc_label = "Invoice" if has_tax else "Bill"
    info_style = styles["Normal"]
    elements.append(Paragraph(f"<b>{doc_label}:</b> {sale.invoice_number}", info_style))
    elements.append(
        Paragraph(f"<b>Date:</b> {_india_date(sale.invoice_date)}", info_style)
    )

    customer_name = sale.customer.name if sale.customer else "Walk-in Customer"
    # Paragraph parses markup and the name can come from the public checkout:
    # escape it so "<img src=http://...>" is text, not a request from this server.
    elements.append(Paragraph(f"<b>Customer:</b> {escape(customer_name)}", info_style))
    away = any(getattr(x, "igst_amount", None) for x in sale.items)
    if away:
        elements.append(
            Paragraph(
                f"<b>Place of supply:</b> {gst.place_name(sale.place_of_supply)}",
                info_style,
            )
        )
    elements.append(Spacer(1, 20))

    # --- Table Data ---
    taxes = ["IGST"] if away else ["CGST", "SGST"]
    header = ["Item Name", "Qty", "Price", *taxes, "Total"]
    data = [header if has_tax else ["Item Name", "Qty", "Price", "Total"]]

    from decimal import Decimal

    total_cgst = Decimal("0.0")
    total_sgst = Decimal("0.0")
    total_igst = Decimal("0.0")
    grand_total = Decimal("0.0")

    if sale.items:
        for item in sale.items:
            # Check for tax attributes, default to 0 if not present
            cgst = getattr(item, "cgst_amount", Decimal("0.0"))
            sgst = getattr(item, "sgst_amount", Decimal("0.0"))

            # Use price from item if possible, fallback to cost_price if named differently
            price = getattr(item, "price_at_sale", Decimal("0.0"))

            # Try to get item name
            item_name = getattr(item, "description", None) or "Unknown Item"
            if item.item:
                item_name = getattr(item.item, "name", item_name)

            qty = getattr(item, "quantity", 0)

            # Check how total is stored on item, recalculate if necessary
            line_total = getattr(
                item, "total_price", (price * Decimal(str(qty))) + cgst + sgst
            )

            shown = str(qty)
            if getattr(item, "timber_unit", None):  # timber is priced per billed unit
                shown = f"{item.timber_qty:g} {item.timber_unit}"
                item_name = Paragraph(
                    escape(item_name), styles["Normal"]
                )  # long: wraps

            row = [item_name, shown, f"Rs. {price:.2f}"]
            igst = getattr(item, "igst_amount", None) or Decimal("0.0")
            if has_tax:
                shares = [igst] if away else [cgst, sgst]
                row += [f"Rs. {v:.2f}" for v in shares]
            row.append(f"Rs. {line_total:.2f}")
            data.append(row)

            total_cgst += cgst
            total_sgst += sgst
            total_igst += igst
            grand_total += line_total

    # Fallback to sale total amount if no items or line totals don't match
    if grand_total == Decimal("0.0") and sale.total_amount:
        grand_total = sale.total_amount

    # --- Table Styling ---
    col_widths = [150, 50, 80, 80, 80, 80] if has_tax else [230, 50, 100, 100]
    if has_tax and away:
        col_widths = [200, 50, 90, 90, 90]
    table = Table(data, colWidths=col_widths)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.grey),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 12),
                ("BACKGROUND", (0, 1), (-1, -1), colors.beige),
                ("GRID", (0, 0), (-1, -1), 1, colors.black),
            ]
        )
    )
    elements.append(table)
    elements.append(Spacer(1, 20))

    # --- Footer (Totals) ---
    right_align_style = ParagraphStyle(
        "RightAlign",
        parent=styles["Normal"],
        alignment=2,  # Right
    )
    if has_tax:
        sums = (
            [("IGST", total_igst)]
            if away
            else [("CGST", total_cgst), ("SGST", total_sgst)]
        )
        for name, value in sums:
            elements.append(
                Paragraph(f"<b>{name} Total:</b> Rs. {value:.2f}", right_align_style)
            )
    discount = sale.discount or Decimal("0.0")
    if discount > 0:
        elements.append(
            Paragraph(f"<b>Discount:</b> -Rs. {discount:.2f}", right_align_style)
        )
    # the bill's own total is authoritative (it already has the discount taken off)
    grand_total = sale.total_amount if sale.total_amount is not None else grand_total
    elements.append(
        Paragraph(f"<b>Grand Total:</b> Rs. {grand_total:.2f}", right_align_style)
    )

    # A bill made from an order says which order, and what is still to pay on it
    order = object_session(sale).query(Order).filter(Order.sale_id == sale.id).first()
    if order is not None:
        received = Decimal(order.advance_paid or 0)
        elements.append(Spacer(1, 10))
        elements.append(Paragraph(f"<b>Order:</b> {order.order_number}", info_style))
        elements.append(
            Paragraph(f"<b>Received so far:</b> Rs. {received:.2f}", right_align_style)
        )
        elements.append(
            Paragraph(
                f"<b>Balance due:</b> Rs. {max(Decimal(grand_total) - received, Decimal('0')):.2f}",
                right_align_style,
            )
        )

    # Build PDF
    doc.build(elements)
    return buffer.getvalue()


def render_credit_note_pdf(ret, profile: dict) -> bytes:
    """
    Draw the PDF credit note for a return: the shop (name and GSTIN from the letters
    profile), the bill it refers to, each returned line with its GST, the total
    refunded, the reason and how the money went back. Same drawing style as the bill.
    """
    from decimal import Decimal

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    styles = getSampleStyleSheet()
    info = styles["Normal"]
    right = ParagraphStyle("RightAlign", parent=styles["Normal"], alignment=2)
    title = ParagraphStyle(
        "MainTitle", parent=styles["Heading1"], alignment=1, spaceAfter=6
    )
    sale = ret.sale
    elements = [Paragraph(escape(profile.get("name") or "Vriksha Furnitures"), title)]
    if profile.get("gstin"):
        elements.append(Paragraph(f"<b>GSTIN:</b> {escape(profile['gstin'])}", info))
    elements.append(Spacer(1, 10))
    elements.append(Paragraph("<b>CREDIT NOTE</b>", info))
    elements.append(Paragraph(f"<b>Credit note:</b> {ret.credit_note_number}", info))
    elements.append(Paragraph(f"<b>Date:</b> {_india_date(ret.created_at)}", info))
    sold_on = _india_date(sale.invoice_date) if sale.invoice_date else ""
    elements.append(
        Paragraph(f"<b>Against bill:</b> {sale.invoice_number} dated {sold_on}", info)
    )
    customer = sale.customer.name if sale.customer else "Walk-in Customer"
    elements.append(Paragraph(f"<b>Customer:</b> {escape(customer)}", info))
    elements.append(Spacer(1, 16))

    away = any(line.igst_amount for line in ret.items)
    if away:
        elements.insert(
            -1,
            Paragraph(
                f"<b>Place of supply:</b> {gst.place_name(sale.place_of_supply)}", info
            ),
        )
    taxes = ["IGST"] if away else ["CGST", "SGST"]
    data = [["Item", "Qty", "Taxable", *taxes, "Refund"]]
    for line in ret.items:
        data.append(
            [
                (  # a timber line says a lot: let it wrap
                    Paragraph(escape(line.item_name or "Item"), info)
                    if line.sale_item and line.sale_item.timber_unit
                    else line.item_name or "Item"
                ),
                str(line.quantity),
                f"Rs. {line.taxable_value:.2f}",
                *(
                    f"Rs. {v:.2f}"
                    for v in (
                        [line.igst_amount]
                        if away
                        else [line.cgst_amount, line.sgst_amount]
                    )
                ),
                f"Rs. {line.amount:.2f}",
            ]
        )
    widths = [190, 40, 90, 80, 90] if away else [150, 40, 80, 70, 70, 80]
    table = Table(data, colWidths=widths)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.grey),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("BACKGROUND", (0, 1), (-1, -1), colors.beige),
                ("GRID", (0, 0), (-1, -1), 1, colors.black),
            ]
        )
    )
    elements += [table, Spacer(1, 16)]
    refund = Decimal(ret.refund_amount)
    elements.append(Paragraph(f"<b>Total refunded:</b> Rs. {refund:.2f}", right))
    elements.append(
        Paragraph(
            f"<b>Refunded by:</b> {escape(ret.refund_method.replace('_', ' '))}", right
        )
    )
    elements.append(Spacer(1, 10))
    elements.append(Paragraph(f"<b>Reason:</b> {escape(ret.reason)}", info))
    doc.build(elements)
    return buffer.getvalue()
