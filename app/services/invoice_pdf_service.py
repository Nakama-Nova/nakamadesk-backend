from datetime import datetime, timezone
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Spacer, Table, TableStyle
from sqlalchemy.orm import object_session

from app.models.order import Order
from app.models.sale import Sale
from app.services import gst, letter_service
from app.services.letter_pdf_service import (
    P,
    Seal,
    Stamp,
    _grid,
    _kv,
    _totals,
    amount_in_words,
    document,
    money,
    safe,
)
from app.services.profit_service import IST_AHEAD

GREEN, RED = colors.HexColor("#1E5B36"), colors.HexColor("#A32A1E")


def _india_date(stamp: datetime) -> str:
    """Bills are stamped in UTC; the paper shows the day in India."""
    if stamp.tzinfo:  # credit notes come back in the database session's zone
        stamp = stamp.astimezone(timezone.utc)
    return (stamp + IST_AHEAD).strftime("%d %b %Y")


def _figure(amount) -> str:
    """money() without "Rs.": in the tax tables the column heading says it, so six fit."""
    return money(amount).replace("Rs. ", "")


def _sealed(head: dict, paid: bool = False) -> KeepTogether:
    """The accounts seal under "For <shop>", with a PAID stamp beside it when settled."""
    name = head["name"]
    seal = [P(f"For {safe(name)}", "small_right"), Seal(name, "ACCOUNTS")]
    stamp = Stamp(name, "PAID", GREEN) if paid else ""
    row = Table([[stamp, seal]], colWidths=[83 * mm, 83 * mm], hAlign="LEFT")
    row.setStyle(
        TableStyle(
            [("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("ALIGN", (1, 0), (1, 0), "RIGHT")]
        )
    )
    return KeepTogether([Spacer(1, 10), row])


def render_invoice_pdf(sale: Sale) -> bytes:
    """
    Draw the PDF bill for a completed sale, on the shop's letterhead, and return it.

    Drawn in memory and never written to disk, so it works wherever the server runs
    (a serverless disk is read-only) and two people printing at once cannot clash.

    Args:
        sale (Sale): The sale model instance containing transaction data and items.

    Returns:
        bytes: The PDF document.
    """
    db = object_session(sale)
    # A shop that is not GST-registered charges no tax (tax_total == 0), so the
    # document is a plain "Bill" with no CGST/SGST columns. Once items carry a
    # GST rate, the same code prints the full tax invoice. Goods going to another
    # state carry IGST in place of CGST and SGST.
    away = any(line.igst_amount for line in sale.items)
    has_tax = bool(sale.tax_total)
    # The discount is kept on the lines (older bills only have it on the whole bill)
    cut = any(line.discount for line in sale.items)
    label = "Invoice" if has_tax else "Bill"
    customer_name = sale.customer.name if sale.customer else "Walk-in Customer"
    # safe(): Paragraph parses markup and the name can come from the public checkout,
    # so "<img src=http://...>" must be text, not a request from this server.
    about = [
        (f"{label} no.", safe(sale.invoice_number)),
        ("Date", _india_date(sale.invoice_date)),
        ("Customer", safe(customer_name)),
    ]
    if away:
        about.append(("Place of supply", gst.place_name(sale.place_of_supply)))
    story = [
        _kv(about),
        Spacer(1, 10),
    ]

    rows = []
    total_cgst = total_sgst = total_igst = lines_total = Decimal("0")
    for number, line in enumerate(sale.items or [], 1):
        name = line.item.name if line.item else line.description or "Unknown Item"
        qty = str(line.quantity)
        if line.timber_unit:  # timber is priced per billed unit
            qty = f"{line.timber_qty:g} {line.timber_unit}"
        cgst = line.cgst_amount or Decimal("0")
        sgst = line.sgst_amount or Decimal("0")
        igst = line.igst_amount or Decimal("0")
        shown = _figure if has_tax else money
        row = [str(number), safe(name), qty, shown(line.price_at_sale or 0)]
        if cut:
            row.append(shown(line.discount or 0))
        if has_tax:
            row += [_figure(igst)] if away else [_figure(cgst), _figure(sgst)]
        row.append(shown(line.total_price or 0))
        rows.append(row)
        total_cgst += cgst
        total_sgst += sgst
        total_igst += igst
        lines_total += line.total_price or Decimal("0")

    if has_tax and away:
        header = ["#", "Item", "Qty", "Price Rs.", "IGST Rs.", "Total Rs."]
        widths = [8 * mm, 66 * mm, 22 * mm, 23 * mm, 22 * mm, 27 * mm]
        right = (2, 3, 4, 5)
    elif has_tax:
        header = ["#", "Item", "Qty", "Price Rs.", "CGST Rs.", "SGST Rs.", "Total Rs."]
        widths = [8 * mm, 44 * mm, 22 * mm, 23 * mm, 22 * mm, 22 * mm, 27 * mm]
        right = (2, 3, 4, 5, 6)
    else:
        header = ["#", "Item", "Qty", "Price", "Total"]
        widths = [10 * mm, 78 * mm, 22 * mm, 28 * mm, 28 * mm]
        right = (2, 3, 4)
    if cut:  # a discount column after the price, the same table width
        room = 19 * mm
        header.insert(4, "Disc. Rs." if has_tax else "Discount")
        widths.insert(4, room)
        widths[1] -= 14 * mm
        widths[2] -= 5 * mm
        right = tuple(range(2, len(header)))
    story += [_grid(header, rows, widths, right_cols=right), Spacer(1, 4)]

    # the bill's own total is authoritative (it already has the discount taken off)
    total = sale.total_amount if sale.total_amount is not None else lines_total
    totals = []
    if cut:  # value, less discount, is what GST is worked on
        totals += [
            ("Value", money(sale.sub_total)),
            ("Discount", "- " + money(sale.discount)),
        ]
        if has_tax:
            totals.append(("Taxable value", money(sale.sub_total - sale.discount)))
    if has_tax and away:
        totals.append(("IGST total", money(total_igst)))
    elif has_tax:
        totals += [("CGST total", money(total_cgst)), ("SGST total", money(total_sgst))]
    if not cut and (sale.discount or 0) > 0:
        totals.append(("Discount", "- " + money(sale.discount)))
    totals.append(("Grand total", money(total)))
    story += [
        _totals(totals),
        Spacer(1, 6),
        P(amount_in_words(total), "words"),
    ]

    # A bill made from an order says which order, and what is still to pay on it
    order = db.query(Order).filter(Order.sale_id == sale.id).first()
    if order is not None:
        received = Decimal(order.advance_paid or 0)
        due = max(Decimal(total) - received, Decimal("0"))
        story += [
            Spacer(1, 10),
            _kv([("Order no.", safe(order.order_number))]),
            _totals(
                [("Received so far", money(received)), ("Balance due", money(due))]
            ),
        ]

    head = letter_service.get_profile(db)
    if sale.order_status == "cancelled":  # no seal: it is no longer a bill to act on
        story += [Spacer(1, 14), Stamp(head["name"], "CANCELLED", RED)]
    else:
        story.append(_sealed(head, bool(total) and not sale.balance_due))

    return document(
        head,
        sale.invoice_number,
        "TAX INVOICE" if has_tax else "BILL",
        story,
    )


def render_credit_note_pdf(ret, profile: dict) -> bytes:
    """
    Draw the PDF credit note for a return: on the shop's letterhead, the bill it refers
    to, each returned line with its GST, the total refunded, the reason and how the
    money went back.
    """
    sale = ret.sale
    sold_on = _india_date(sale.invoice_date) if sale.invoice_date else ""
    customer = sale.customer.name if sale.customer else "Walk-in Customer"
    away = any(line.igst_amount for line in ret.items)
    rows = [
        [
            safe(line.item_name or "Item"),
            str(line.quantity),
            _figure(line.taxable_value),
            *(
                [_figure(line.igst_amount)]
                if away
                else [_figure(line.cgst_amount), _figure(line.sgst_amount)]
            ),
            _figure(line.amount),
        ]
        for line in ret.items
    ]
    about = [
        ("Credit note no.", safe(ret.credit_note_number)),
        ("Date", _india_date(ret.created_at)),
        ("Against bill", f"{safe(sale.invoice_number)} dated {sold_on}"),
        ("Customer", safe(customer)),
    ]
    if away:
        about.append(("Place of supply", gst.place_name(sale.place_of_supply)))
    taxes = ["IGST Rs."] if away else ["CGST Rs.", "SGST Rs."]
    widths = [54 * mm, 14 * mm, 28 * mm, 21 * mm, 21 * mm, 28 * mm]
    if away:
        widths = [75 * mm, 14 * mm, 28 * mm, 21 * mm, 28 * mm]
    refund = Decimal(ret.refund_amount)
    story = [
        _kv(about),
        Spacer(1, 10),
        _grid(
            ["Item", "Qty", "Taxable Rs.", *taxes, "Refund Rs."],
            rows,
            widths,
            right_cols=tuple(range(1, len(widths))),
        ),
        Spacer(1, 4),
        _totals([("Total refunded", money(refund))]),
        Spacer(1, 6),
        P(amount_in_words(refund), "words"),
        Spacer(1, 10),
        _kv(
            [
                ("Refunded by", safe(ret.refund_method.replace("_", " "))),
                ("Reason", safe(ret.reason)),
            ]
        ),
    ]
    story.append(_sealed(profile))
    return document(profile, ret.credit_note_number, "CREDIT NOTE", story)
