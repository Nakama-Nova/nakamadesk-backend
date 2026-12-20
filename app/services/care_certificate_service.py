"""
Wood Authenticity & Care Certificate PDF generator using ReportLab.
"""

import io
from datetime import date

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas


def generate_care_certificate_pdf(order) -> bytes:
    """Render a single-page Wood Authenticity & Care Certificate PDF for an order."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4

    # Outer decorative border
    c.setStrokeColor(colors.HexColor("#78350f"))
    c.setLineWidth(2.5)
    c.rect(16 * mm, 16 * mm, w - 32 * mm, h - 32 * mm)
    c.setLineWidth(0.75)
    c.rect(19 * mm, 19 * mm, w - 38 * mm, h - 38 * mm)

    y = h - 38 * mm
    c.setFont("Helvetica-Bold", 20)
    c.setFillColor(colors.HexColor("#451a03"))
    c.drawCentredString(w / 2, y, "VRIKSHA STUDIOS")
    y -= 8 * mm
    c.setFont("Helvetica-Bold", 14)
    c.setFillColor(colors.HexColor("#78350f"))
    c.drawCentredString(w / 2, y, "Certificate of Wood Authenticity & Care")

    y -= 14 * mm
    c.setStrokeColor(colors.HexColor("#d6d3d1"))
    c.line(28 * mm, y, w - 28 * mm, y)

    y -= 12 * mm
    c.setFont("Helvetica", 11)
    c.setFillColor(colors.black)
    cust_name = getattr(order, "customer_name", None) or "Valued Patron"
    c.drawString(28 * mm, y, f"Order Number: {order.order_number}")
    c.drawRightString(w - 28 * mm, y, f"Issued: {date.today().isoformat()}")
    y -= 7 * mm
    c.drawString(28 * mm, y, f"Patron: {cust_name}")

    specs = getattr(order, "custom_specs", None) or {}
    wood_type = specs.get("wood_type") or "Seasoned Natural Hardwood"
    y -= 7 * mm
    c.drawString(28 * mm, y, f"Primary Timber: {wood_type}")

    y -= 12 * mm
    c.setFont("Helvetica-Bold", 11)
    c.drawString(28 * mm, y, "Crafted Pieces:")
    y -= 7 * mm
    c.setFont("Helvetica", 10.5)
    for item in getattr(order, "items", None) or []:
        name = getattr(item, "item_name", None) or "Bespoke Piece"
        qty = getattr(item, "quantity", 1)
        c.drawString(32 * mm, y, f"- {name} (Qty: {qty})")
        y -= 6 * mm
        if y < 95 * mm:
            break

    y -= 8 * mm
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(colors.HexColor("#451a03"))
    c.drawString(28 * mm, y, "Authenticity Guarantee")
    y -= 6 * mm
    c.setFont("Helvetica", 10)
    c.setFillColor(colors.black)
    c.drawString(
        28 * mm,
        y,
        "This piece is handcrafted by master artisans at Vriksha Studios from genuine, responsibly",
    )
    y -= 5 * mm
    c.drawString(
        28 * mm,
        y,
        "sourced timber, seasoned and finished for multi-generational durability.",
    )

    y -= 12 * mm
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(colors.HexColor("#451a03"))
    c.drawString(28 * mm, y, "Recommended Care Instructions")
    c.setFont("Helvetica", 10)
    c.setFillColor(colors.black)
    tips = [
        "1. Dust gently with a soft, dry cotton cloth; avoid harsh chemical sprays or abrasives.",
        "2. Keep away from prolonged direct sunlight, standing water, and extreme heat sources.",
        "3. Apply natural beeswax or teak/wood-care oil every 6 to 12 months to nourish the grain.",
        "4. Contact Vriksha Studios for periodic professional re-polishing or restoration.",
    ]
    for tip in tips:
        y -= 6 * mm
        c.drawString(28 * mm, y, tip)

    c.setFont("Helvetica-Oblique", 9.5)
    c.setFillColor(colors.HexColor("#57534e"))
    c.drawCentredString(
        w / 2,
        26 * mm,
        "Vriksha Studios · Handcrafted Wood & Temple Art · www.vrikshastudios.com",
    )

    c.showPage()
    c.save()
    return buf.getvalue()
