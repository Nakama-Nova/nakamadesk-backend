"""A delivery challan on the letterhead, one page each for receiver, carrier and us."""

from decimal import Decimal

from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Spacer

from app.services.letter_pdf_service import (
    P,
    _grid,
    _kv,
    _signature,
    day,
    document,
    money,
    safe,
)

REASONS = {
    "delivery": "Delivery to the buyer",
    "job_work": "Sent out for work (job work)",
    "transfer": "Moved between our own places",
    "approval": "Sent on approval",
    "other": "Other",
}
COPIES = (
    "ORIGINAL - for the receiver",
    "DUPLICATE - for the carrier",
    "TRIPLICATE - our copy",
)


def _body(challan) -> list:
    who = [f"<b>{safe(challan.party_name)}</b>"]
    who += [safe(x) for x in (challan.party_address, challan.party_phone) if x]
    if challan.party_gstin:
        who.append(f"GSTIN {safe(challan.party_gstin)}")
    facts = [
        ("Challan no.", challan.number),
        ("Date", day(challan.issued_on)),
        ("Reason", REASONS[challan.reason]),
    ]
    if challan.vehicle_no:
        facts.append(("Vehicle", safe(challan.vehicle_no)))
    if challan.driver_name:
        facts.append(("Driver", safe(challan.driver_name)))

    priced = any(line.get("value") for line in challan.lines)
    back = any(line.get("returned") for line in challan.lines)
    rows = []
    for i, line in enumerate(challan.lines, 1):
        row = [str(i), safe(line["description"]), line["quantity"], safe(line["unit"])]
        if priced:
            row.append(money(line["value"]) if line.get("value") else "-")
        if back:
            got = Decimal(str(line.get("returned") or 0))
            row += [f"{got:g}", f"{Decimal(str(line['quantity'])) - got:g}"]
        rows.append(row)
    header = ["#", "Goods", "Qty", "Unit"] + (["Value"] if priced else [])
    widths = [10, 90, 18, 14, 34] if priced else [10, 120, 20, 16]
    if back:
        header += ["Back", "Still out"]
        widths[1] -= 32
        widths += [16, 16]

    story = [
        _kv(facts),
        Spacer(1, 8),
        P("To", "label"),
        P("<br/>".join(who)),
        Spacer(1, 8),
        _grid(
            header,
            rows,
            [w * mm for w in widths],
            right_cols=(
                (2, 4) + ((5, 6) if back else ())
                if priced
                else (2,) + ((4, 5) if back else ())
            ),
        ),
    ]
    if priced:
        total = sum(float(line.get("value") or 0) for line in challan.lines)
        story += [Spacer(1, 4), P(f"<b>Total value: {money(total)}</b>", "right")]
    if challan.notes:
        story += [Spacer(1, 6), P("Notes", "label"), P(safe(challan.notes))]
    head = challan.letterhead
    story += [
        Spacer(1, 6),
        P("This is not a tax invoice. Goods received in good condition:", "small"),
        _signature(
            "Receiver's name and signature",
            head.get("signatory_name"),
            head.get("signatory_title"),
        ),
    ]
    return story


def render(challan) -> bytes:
    voided = challan.cancelled_at is not None
    story = []
    for n, copy in enumerate(COPIES):
        if n:
            story += [PageBreak(), P("DELIVERY CHALLAN", "title"), Spacer(1, 10)]
        story += [P(copy, "centre"), Spacer(1, 6)]
        if voided:
            story += [P(f"CANCELLED: {safe(challan.cancel_reason)}", "void")]
        story += _body(challan)
    return document(
        challan.letterhead,
        challan.number,
        "DELIVERY CHALLAN",
        story,
        challan.party_name,
        voided,
    )
