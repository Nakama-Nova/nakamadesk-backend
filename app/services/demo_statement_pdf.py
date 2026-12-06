"""A building's statement as an A4 PDF on the letterhead, ending with signature blocks."""

import io
from types import SimpleNamespace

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

from app.services.letter_pdf_service import P, _grid, _kv, _page, day, money, safe

W = 174 * mm  # the text width: A4 less two 18 mm margins
LINE = "_" * 34
BOX_W, BOX_H = 55 * mm, 18 * mm
KINDS = {
    "load": "Load",
    "machine": "Machine",
    "permit": "Permit",
    "fuel": "Fuel",
    "food": "Food",
    "other": "Other",
}
STATES = {
    "at_site": "At site",
    "in_yard": "In our yard",
    "sold": "Sold",
    "written_off": "Written off",
    "in_depot": "In timber depot",
}


def _word(text) -> str:
    return str(text or "").replace("_", " ")


def _section(title, body) -> list:
    head = P(title, "bold")
    head.keepWithNext = True  # never a heading alone at the foot of a page
    return [Spacer(1, 10), head, Spacer(1, 3), body]


def _signature_picture(data):
    """The signature at a size that fits its box, or an empty space to sign in."""
    if data:
        img = Image(io.BytesIO(data))
        scale = min(BOX_W / img.imageWidth, BOX_H / img.imageHeight)
        img.drawWidth, img.drawHeight, img.hAlign = (
            img.imageWidth * scale,
            img.imageHeight * scale,
            "LEFT",
        )
        return img
    return Spacer(1, BOX_H)


def _signatures(b, printed_by, signature, printed_on) -> list:
    other = "Department representative" if b.client_kind == "government" else "Owner"
    cells = [
        [Spacer(1, BOX_H), _signature_picture(signature)],
        [P(LINE), P(LINE)],
        [
            P(f"{other} of the building<br/>{safe(b.client_name)}", "small"),
            P(
                f"Prepared by {safe(printed_by)}<br/>Printed on {day(printed_on)}",
                "small",
            ),
        ],
    ]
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
    return [P("Signatures", "bold"), Spacer(1, 4), t]


def render(b, s: dict, letterhead: dict, printed_by, signature, printed_on) -> bytes:
    """b the building, s its statement (services.demolition_service.statement), signature the
    picture of whoever prints it (or None), printed_on a date."""
    number = f"{b.code} statement"
    page = _page(
        SimpleNamespace(
            payload={"letterhead": letterhead},
            status="issued",
            number=number,
            foot="Printed from the system; the signatures below make it a record.",
        )
    )
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=48 * mm,
        bottomMargin=24 * mm,
        title=f"{b.code} {b.name}",
        author=letterhead.get("name") or "",
    )
    m, spent = s["money"], s["spent"]
    we_pay = m["direction"] == "we_pay"
    story = [P("DEMOLITION STATEMENT", "title"), Spacer(1, 6)]
    story.append(
        _kv(
            [
                ("Building", f"{safe(b.name)} ({b.code})"),
                ("Party", f"{safe(b.client_name)} ({b.client_kind})"),
                ("Contact", safe(b.contact)),
                ("Address", safe(b.address)),
                ("Order or tender", safe(b.order_no)),
                ("Agreement date", day(b.agreement_date) if b.agreement_date else "-"),
                ("Finish by", day(b.deadline) if b.deadline else "-"),
                ("Status", _word(b.status).capitalize()),
            ]
        )
    )
    story += _section(
        "Money",
        _kv(
            [
                (
                    "Agreed amount",
                    f"{money(m['agreed'])} ({'we pay' if we_pay else 'they pay us'})",
                ),
                ("Paid so far", f"{money(m['paid'])} in {m['payments']} payment(s)"),
                ("Balance", money(m["balance"])),
                ("Deposit held", money(m["deposit_held"])),
            ]
        ),
    )
    if s["dues"]:
        story += _section(
            "Instalments",
            _grid(
                ["Due on", "Amount", "Note"],
                [
                    [day(d.due_date), money(d.amount), safe(d.note, "")]
                    for d in s["dues"]
                ],
                [35 * mm, 40 * mm, W - 75 * mm],
                right_cols=(1,),
            ),
        )
    if s["payments"]:
        rows = [
            [
                day(p.paid_on),
                _word(p.purpose).capitalize() + (" (voided)" if p.voided_at else ""),
                f"{_word(p.method)} {p.reference or ''}".strip(),
                money(p.amount),
            ]
            for p in s["payments"]
        ]
        story += _section(
            "Payments",
            _grid(
                ["Date", "For", "How", "Amount"],
                rows,
                [30 * mm, 50 * mm, W - 120 * mm, 40 * mm],
                right_cols=(3,),
            ),
        )
    rows = [
        [
            day(c.spent_on),
            KINDS.get(c.kind, c.kind) + (" (voided)" if c.voided_at else ""),
            " ".join(
                x
                for x in (
                    c.payee,
                    c.vehicle_no,
                    f"{c.trips} trip(s)" if c.trips else None,
                    c.note,
                )
                if x
            )
            or "-",
            money(c.amount),
        ]
        for c in s["costs"]
    ]
    if spent["labour"]:
        rows.append(
            [
                "",
                "Coolies",
                f"{spent['labour_days']} day(s) on this building",
                money(spent["labour"]),
            ]
        )
    if rows:
        story += _section(
            "Costs",
            _grid(
                ["Date", "Kind", "Details", "Amount"],
                rows,
                [30 * mm, 35 * mm, W - 105 * mm, 40 * mm],
                right_cols=(3,),
            ),
        )
    if s["recovered"]:
        rows = [
            [
                _word(
                    " ".join(x for x in (r.kind, r.wood, r.description) if x)
                ).capitalize(),
                f"{r.quantity.normalize():f} {r.unit}",
                STATES.get(r.state, _word(r.state)),
                safe(r.buyer, "") if r.state == "sold" else "",
                money(
                    r.sold_amount
                    if r.state == "sold" and r.sold_amount is not None
                    else r.estimated_value
                ),
            ]
            for r in s["recovered"]
        ]
        story += _section(
            "What came out",
            _grid(
                ["Item", "Quantity", "State", "Buyer", "Sold for / worth"],
                rows,
                [46 * mm, 26 * mm, 28 * mm, 34 * mm, W - 134 * mm],
                right_cols=(4,),
            ),
        )
    story += _section(
        "Result",
        _kv(
            [
                ("Sold (before tax)", money(s["sold"])),
                ("Spent", money(spent["total"])),
                ("Cash result", money(s["cash_result"])),
                ("Still unsold", f"{money(s['yard_estimate'])} (estimate)"),
                ("Result with unsold", money(s["result_with_yard"])),
            ]
        ),
    )
    story += [
        Spacer(1, 16),
        KeepTogether(_signatures(b, printed_by, signature, printed_on)),
    ]
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return buf.getvalue()
