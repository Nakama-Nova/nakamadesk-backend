"""The agreement as an A4 PDF on the letterhead, with both signature blocks."""

import io

from reportlab.lib.colors import Color
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image,
    KeepTogether,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.services import media_service
from app.services.labour_service import IST
from app.services.letter_pdf_service import P, Seal, _page, day, safe

LINE = "_" * 34
BOX_W, BOX_H = 55 * mm, 18 * mm


def printable(text: str) -> str:
    return (text or "").replace("₹", "Rs. ")  # the PDF font has no rupee sign


def _picture(key, store):
    """The signature at a size that fits its box, or an empty space to sign in."""
    if key:
        try:
            data = media_service.read_private(
                key, media_service.MAX_BYTES["image"], store
            )
        except KeyError:
            data = None
        if data:
            img = Image(io.BytesIO(data))
            scale = min(BOX_W / img.imageWidth, BOX_H / img.imageHeight)
            img.drawWidth = img.imageWidth * scale
            img.drawHeight = img.imageHeight * scale
            img.hAlign = "LEFT"
            return img
    return Spacer(1, BOX_H)


def _two_columns(cells) -> Table:
    t = Table(cells, colWidths=[83 * mm, 83 * mm], hAlign="LEFT")
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                ("VALIGN", (0, -1), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    return t


def _signatures(row, p, store, final) -> list:
    shop = safe(p["letterhead"]["name"])
    ours = [f"For {shop} (Contractor)", safe(p.get("approver_name"), "Name:")]
    if row.approved_at:
        ours.append(f"Approved on {day(row.approved_at.astimezone(IST).date())}")
    out = [
        Spacer(1, 10),
        _two_columns(
            [
                [Spacer(1, BOX_H), _picture(row.approver_signature_key, store)],
                [P(LINE), P(LINE)],
                [
                    P(
                        f"Owner of the building<br/>{safe(p.get('party_name'))}",
                        "small",
                    ),
                    [P("<br/>".join(ours), "small")]
                    # the seal only on an agreement the owner has approved
                    + (
                        [Seal(p["letterhead"]["name"], align="LEFT")]
                        if final and row.approved_at
                        else []
                    ),
                ],
            ]
        ),
    ]
    if p.get("preparer_name"):
        out += [Spacer(1, 6), P(f"Prepared by {safe(p['preparer_name'])}", "small")]
        if row.preparer_signature_key:
            out.append(_picture(row.preparer_signature_key, store))
    witness = f"{LINE}<br/>Name and address:<br/><br/>{LINE}"
    out += [
        Spacer(1, 14),
        _two_columns(
            [
                [P("Witness 1", "label"), P("Witness 2", "label")],
                [Spacer(1, 20), Spacer(1, 20)],
                [P(witness, "small"), P(witness, "small")],
            ]
        ),
    ]
    return out


def render(row, payload: dict, store=None) -> bytes:
    stamp = {"draft": "DRAFT", "pending": "DRAFT", "cancelled": "CANCELLED"}.get(
        row.status
    )
    base = _page(
        payload["letterhead"],
        row.number,
        foot="Both parties sign or initial every page.",
    )

    def page(canvas, doc):
        base(canvas, doc)
        if stamp:
            width, height = A4
            canvas.saveState()
            canvas.translate(width / 2, height / 2)
            canvas.rotate(40)
            canvas.setFillColor(Color(0.7, 0.15, 0.12, alpha=0.18))
            canvas.setFont("Helvetica-Bold", 90)
            canvas.drawCentredString(0, 0, stamp)
            canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=48 * mm,
        bottomMargin=24 * mm,
        title=f"{row.number} {row.title}",
        author=payload["letterhead"]["name"],
    )
    story = [
        P(safe(printable(row.title).upper()), "title"),
        Spacer(1, 4),
        P(row.number, "centre"),
        Spacer(1, 10),
    ]
    text = printable(row.body).replace("\r\n", "\n")
    blocks = [[P(safe(b)), Spacer(1, 7)] for b in text.split("\n\n") if b.strip()]
    for block in blocks[:-2]:
        story += block
    # the signatures never sit on a page without some of the wording
    tail = [item for block in blocks[-2:] for item in block]
    story.append(KeepTogether(tail + _signatures(row, payload, store, stamp is None)))
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()
