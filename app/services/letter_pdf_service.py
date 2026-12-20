"""
Draws an official letter (quotation, order confirmation, purchase receipt, completion
certificate) as an A4 PDF, entirely from the snapshot stored in letter.payload, so a
letter prints the same every time. Letterhead on every page, the number and a "system
generated" line in the footer, and a VOID watermark on a letter that was voided.
"""

import io
import math
import os
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    Flowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.services.brand import LOGO_PATH, LOGO_RATIO, WEBSITE, contact_lines

BROWN = colors.HexColor("#5A2A06")
BLUE = colors.HexColor("#17406D")
GOLD = colors.HexColor("#BF830B")
WARM = colors.HexColor("#FBF6EC")
TEXT = colors.HexColor("#3A1B04")
MUTED = colors.HexColor("#7A5A3C")

TITLES = {
    "quotation": "QUOTATION",
    "order_confirmation": "ORDER CONFIRMATION AND ADVANCE RECEIPT",
    "purchase_receipt": "PURCHASE RECEIPT",
    "purchase_order": "PURCHASE ORDER",
    "completion_certificate": "CERTIFICATE OF COMPLETION",
    "offer_letter": "OFFER OF EMPLOYMENT",
    "payslip": "PAYSLIP",
    "experience_letter": "EXPERIENCE AND RELIEVING LETTER",
    "appointment_letter": "LETTER OF APPOINTMENT",
    "salary_certificate": "SALARY CERTIFICATE",
    "salary_revision": "SALARY REVISION",
    "warning_letter": "WARNING LETTER",
    "registration_details": "ESI AND PF JOINING DETAILS",
    "resignation_acceptance": "ACCEPTANCE OF RESIGNATION",
    "exit_checklist": "EXIT CHECKLIST",
    "final_settlement": "FULL AND FINAL SETTLEMENT",
}


# ------------------------------------------------------------ text helpers
def safe(text, fallback="-") -> str:
    """Escape user text (reportlab reads <tags>) and keep its line breaks."""
    text = (text or "").strip()
    return escape(text).replace("\n", "<br/>") if text else fallback


def method_word(method) -> str:
    return "UPI" if method == "upi" else safe((method or "").title())


def day(iso) -> str:
    return date.fromisoformat(str(iso)[:10]).strftime("%d %b %Y") if iso else "-"


_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
         "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]  # fmt: skip
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]  # fmt: skip


def _below_hundred(n: int) -> str:
    return _ONES[n] if n < 20 else " ".join(w for w in (_TENS[n // 10], _ONES[n % 10]) if w)  # fmt: skip


def _below_thousand(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    words = [f"{_ONES[hundreds]} Hundred"] if hundreds else []
    if rest:
        words.append(_below_hundred(rest))
    return " ".join(words)


def _indian_words(n: int) -> str:
    """12,34,567 -> Twelve Lakh Thirty Four Thousand Five Hundred Sixty Seven."""
    if n == 0:
        return "Zero"
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1_000)
    if crore:
        parts.append(f"{_indian_words(crore)} Crore")
    if lakh:
        parts.append(f"{_below_hundred(lakh)} Lakh")
    if thousand:
        parts.append(f"{_below_hundred(thousand)} Thousand")
    if n:
        parts.append(_below_thousand(n))
    return " ".join(parts)


def amount_in_words(amount) -> str:
    """1250.50 -> "Rupees One Thousand Two Hundred Fifty and Fifty Paise Only"."""
    value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rupees, paise = divmod(int(value * 100), 100)
    words = f"Rupees {_indian_words(rupees)}"
    if paise:
        words += f" and {_below_hundred(paise)} Paise"
    return f"{words} Only"


def money(amount) -> str:
    """Indian digit grouping: 123456.5 -> Rs. 1,23,456.50 (Helvetica has no rupee sign)."""
    value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole, frac = f"{abs(value):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"{'-' if value < 0 else ''}Rs. {whole}.{frac}"


# ------------------------------------------------------------------ styles
def _style(name, **kw) -> ParagraphStyle:
    base = dict(fontName="Helvetica", fontSize=10, leading=14, textColor=TEXT)
    base.update(kw)
    return ParagraphStyle(name, **base)


S = {
    "body": _style("body"),
    "small": _style("small", fontSize=8.5, leading=12, textColor=MUTED),
    "title": _style("title", fontName="Helvetica-Bold", fontSize=14, leading=18, alignment=TA_CENTER, textColor=BROWN),  # fmt: skip
    "label": _style("label", fontName="Helvetica-Bold", fontSize=9, textColor=MUTED),
    "head": _style(
        "head", fontName="Helvetica-Bold", fontSize=9, textColor=colors.white
    ),
    "head_right": _style(
        "head_right",
        fontName="Helvetica-Bold",
        fontSize=9,
        textColor=colors.white,
        alignment=TA_RIGHT,
    ),
    "right": _style("right", alignment=TA_RIGHT),
    "small_right": _style(
        "small_right", fontSize=8.5, leading=12, textColor=MUTED, alignment=TA_RIGHT
    ),
    "bold": _style("bold", fontName="Helvetica-Bold"),
    "words": _style("words", fontName="Helvetica-Oblique"),
    "void": _style(
        "void", fontName="Helvetica-Bold", textColor=colors.HexColor("#B3261E")
    ),
    "centre": _style("centre", alignment=TA_CENTER, textColor=BROWN),
}


def P(text, style="body") -> Paragraph:
    return Paragraph(text, S[style])


def _kv(rows) -> Table:
    """Label / value pairs, two columns."""
    t = Table(
        [[P(k, "label"), P(v)] for k, v in rows],
        colWidths=[38 * mm, 128 * mm],
        hAlign="LEFT",
    )
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 2), ("TOPPADDING", (0, 0), (-1, -1), 2)]))  # fmt: skip
    return t


def _grid(header, rows, widths, right_cols=()) -> Table:
    data = [
        [
            P(h, "head_right" if i in right_cols else "head")
            for i, h in enumerate(header)
        ]
    ] + [
        [P(c, "right" if i in right_cols else "body") for i, c in enumerate(r)]
        for r in rows
    ]
    t = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), BROWN),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, WARM]),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#E6D9C2")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return t


def _totals(rows) -> Table:
    """Right-aligned summary lines; the last row is drawn bold."""
    last = len(rows) - 1
    t = Table(
        [
            [P(k, "bold" if i == last else "body"), P(v, "right")]
            for i, (k, v) in enumerate(rows)
        ],
        colWidths=[126 * mm, 40 * mm],
        hAlign="LEFT",
    )
    t.setStyle(TableStyle([("LINEABOVE", (0, last), (-1, last), 0.8, GOLD), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))  # fmt: skip
    return t


def _signature(left, right_name, right_title) -> Table:
    """A line to sign on. left is who signs on the left, right_* the shop's signatory."""
    line = "_" * 34
    cells = [[P(line if left else ""), P(line, "right")], [P(left, "small"), P(f"{safe(right_name, '')}<br/>{safe(right_title, '')}", "small_right")]]  # fmt: skip
    t = Table(cells, colWidths=[83 * mm, 83 * mm], hAlign="LEFT")
    t.setStyle(TableStyle([("TOPPADDING", (0, 0), (-1, 0), 22)]))
    return t


# ------------------------------------------------------------------ bodies
def _lines_table(p) -> list:
    rows = [
        [
            str(i),
            safe(line["description"]),
            str(line["quantity"]),
            money(line["unit_price"]),
            money(line["amount"]),
        ]
        for i, line in enumerate(p["lines"], 1)
    ]
    return [
        _grid(
            ["#", "Description", "Qty", "Rate", "Amount"],
            rows,
            [10 * mm, 86 * mm, 14 * mm, 28 * mm, 28 * mm],
            right_cols=(2, 3, 4),
        ),
        Spacer(1, 4),
    ]


def _party(p, heading="To") -> list:
    party = p["party"]
    lines = [f"<b>{safe(party.get('name'))}</b>"]
    for key in ("address", "phone"):
        if party.get(key):
            lines.append(safe(party[key]))
    return [P(heading, "label"), P("<br/>".join(lines)), Spacer(1, 8)]


def _notes(p) -> list:
    out = []
    if p.get("notes"):
        out += [Spacer(1, 6), P("Notes", "label"), P(safe(p["notes"]))]
    if p.get("terms"):
        out += [Spacer(1, 6), P("Terms", "label")]
        out += [P(f"{i}. {safe(t)}", "small") for i, t in enumerate(p["terms"], 1)]
    return out


def _quotation(letter, p) -> list:
    return [
        _kv(
            [
                ("Quotation no.", safe(letter.number)),
                ("Date", day(letter.issued_on)),
                ("Valid until", day(p.get("valid_until"))),
            ]
        ),
        Spacer(1, 8),
        *_party(p),
        P(f"<b>Subject:</b> {safe(letter.subject)}"),
        Spacer(1, 6),
        *_lines_table(p),
        _totals([("Total", money(p["total"]))]),
        Spacer(1, 4),
        P(amount_in_words(p["total"]), "words"),
        *_notes(p),
    ]


def _purchase_order(letter, p) -> list:
    rows = [
        [str(i), safe(x["description"]), safe(x["quantity"]), safe(x["unit"]), money(x["rate"]), money(x["amount"])]
        for i, x in enumerate(p["lines"], 1)
    ]  # fmt: skip
    facts = [("Order no.", safe(letter.number)), ("Date", day(letter.issued_on))]
    if p.get("deliver_by"):
        facts.append(("Deliver by", day(p["deliver_by"])))
    if p.get("deliver_to"):
        facts.append(("Deliver to", safe(p["deliver_to"])))
    if p.get("payment_terms"):
        facts.append(("Payment", safe(p["payment_terms"])))
    party = dict(p["party"])
    out = [_kv(facts), Spacer(1, 8), *_party({"party": party}, "Supplier")]
    if party.get("gstin"):
        out.insert(-2, P(f"GSTIN {safe(party['gstin'])}", "small"))
    out += [
        _grid(
            ["#", "Goods", "Qty", "Unit", "Rate", "Amount"],
            rows,
            [10 * mm, 76 * mm, 18 * mm, 16 * mm, 24 * mm, 28 * mm],
            right_cols=(2, 4, 5),
        ),
        Spacer(1, 4),
        _totals([("Total", money(p["total"]))]),
        Spacer(1, 4),
        P(amount_in_words(p["total"]), "words"),
        P("Prices and GST as agreed. Please confirm you can supply on these terms.", "small"),
        *_notes(p),
        Spacer(1, 10),
        KeepTogether([_signature("Supplier's acceptance", p["letterhead"].get("signatory_name"), p["letterhead"].get("signatory_title"))]),  # fmt: skip
    ]
    return out


def _order_confirmation(letter, p) -> list:
    out = [
        _kv(
            [
                ("Confirmation no.", safe(letter.number)),
                ("Date", day(letter.issued_on)),
                ("Order no.", safe(p.get("order_number"))),
                ("Expected delivery", day(p.get("expected_delivery"))),
            ]
        ),
        Spacer(1, 8),
        *_party(p),
        P(f"<b>Subject:</b> {safe(letter.subject)}"),
        Spacer(1, 6),
        *_lines_table(p),
        _totals(
            [
                ("Order total", money(p["total"])),
                ("Advance received", money(p["advance"])),
                ("Balance due", money(p["balance"])),
            ]
        ),
        Spacer(1, 8),
    ]
    if p.get("payments"):
        rows = [[day(x["paid_on"]), method_word(x["method"]), safe(x.get("reference")), money(x["amount"])] for x in p["payments"]]  # fmt: skip
        out += [P("Payments received", "label"), Spacer(1, 2), _grid(["Date", "Method", "Reference", "Amount"], rows, [30 * mm, 36 * mm, 70 * mm, 30 * mm], right_cols=(3,)), Spacer(1, 8)]  # fmt: skip
    if Decimal(p["advance"]) > 0:
        out.append(P(f"Received with thanks from <b>{safe(p['party'].get('name'))}</b> an advance of {money(p['advance'])} ({amount_in_words(p['advance'])}) against this order.", "body"))  # fmt: skip
    else:
        out.append(P("No advance has been received against this order yet."))
    out += _notes(p)
    return out


def _purchase_receipt(letter, p) -> list:
    pay = p["payment"]
    rows = [[safe(p["description"]), str(p["quantity"]), money(p["amount"])]]
    out = [
        _kv(
            [
                ("Receipt no.", safe(letter.number)),
                ("Date", day(letter.issued_on)),
                ("Piece code", safe(p.get("item_sku"))),
            ]
        ),
        Spacer(1, 8),
        *_party(p, "Bought from"),
        _grid(
            ["Description", "Qty", "Amount"],
            rows,
            [110 * mm, 16 * mm, 40 * mm],
            right_cols=(1, 2),
        ),
        Spacer(1, 4),
        _totals([("Amount paid", money(p["amount"]))]),
        Spacer(1, 4),
        P(amount_in_words(p["amount"]), "words"),
        Spacer(1, 6),
        _kv(
            [
                ("Paid on", day(pay["paid_on"])),
                ("Method", method_word(pay["method"])),
                ("Reference", safe(pay.get("reference"))),
            ]
        ),
        *_notes(p),
        Spacer(1, 10),
        KeepTogether(
            [
                P(f"I, <b>{safe(p['party'].get('name'))}</b>, confirm that I have sold the piece described above to {safe(p['letterhead']['name'])} and received the amount in full."),  # fmt: skip
                _signature("Seller's signature", p["letterhead"].get("signatory_name"), p["letterhead"].get("signatory_title")),  # fmt: skip
            ]
        ),
    ]
    return out


def _completion_certificate(letter, p) -> list:
    r = p["restoration"]
    place = r.get("location")
    head = p["letterhead"]["name"]
    return [
        _kv([("Certificate no.", safe(letter.number)), ("Date", day(letter.issued_on))]),
        Spacer(1, 10),
        P(
            f"This is to certify that the restoration of <b>{safe(r['piece'], safe(r['title']))}</b> "
            f"belonging to <b>{safe(p['party'].get('name'))}</b>"
            f"{' (' + safe(place) + ')' if place else ''} has been completed by {safe(head)}.",
        ),
        Spacer(1, 10),
        _kv(
            [
                ("Project", safe(r["title"])),
                ("Condition found", safe(r.get("condition_notes"))),
                ("Work done", safe(p.get("work_done"))),
                ("Work began", day(r.get("started_on"))),
                ("Completed on", day(p.get("completed_on"))),
                ("Lead artisan", safe(r.get("lead_artisan"))),
            ]
        ),
        *_notes(p),
        Spacer(1, 14),
        KeepTogether([_signature("", p["letterhead"].get("signatory_name"), p["letterhead"].get("signatory_title"))]),  # fmt: skip
    ]


def _sign_off(p) -> list:
    head = p["letterhead"]
    return [
        Spacer(1, 14),
        KeepTogether(
            [_signature("", head.get("signatory_name"), head.get("signatory_title"))]
        ),
    ]


def _offer_letter(letter, p) -> list:
    e, head = p["employee"], p["letterhead"]["name"]
    rows = [
        ("Position", safe(e["designation"])),
        ("Staff no.", safe(e["staff_code"])),
        ("Joining date", day(p["joining_date"])),
        ("Pay", f"<b>{money(p['pay_amount'])}</b> {safe(p['pay_unit'])}"),
        ("Employment", "Part time" if p["employment"] == "part_time" else "Full time"),
        ("Probation", f"{p['probation_months']} months"),
        ("Notice period", f"{p['notice_days']} days"),
    ]
    shift = p.get("shift")
    if shift:
        off = ", ".join(shift["weekly_off"]) or "none"
        rows.append(
            (
                "Working hours",
                f"{safe(shift['name'])}: {shift['start_time']} to {shift['end_time']}; weekly off: {safe(off)}",
            )
        )
    out = [
        _kv([("Letter no.", safe(letter.number)), ("Date", day(letter.issued_on))]),
        Spacer(1, 10),
        *_party(p, "To"),
        P(
            f"Dear {safe(e['name'])}, "
            + (
                "you are appointed to the position of "
                if letter.kind == "appointment_letter"
                else "we are pleased to offer you the position of "
            )
            + f"<b>{safe(e['designation'])}</b> at {safe(head)} on the following terms."
        ),
        Spacer(1, 8),
        _kv(rows),
    ]
    if p.get("leave"):
        out += [Spacer(1, 6), P("Leave in a year (April to March)", "label")]
        for t in p["leave"]:
            days = f"{t['yearly_days']} days" if t["yearly_days"] else "no fixed limit"
            out.append(
                P(
                    f"{safe(t['name'])}: {days}, {'paid' if t['paid'] else 'unpaid'}",
                    "small",
                )
            )
    out += _notes(p)
    out += [
        Spacer(1, 8),
        P(
            "Please sign below to accept these terms."
            if letter.kind == "appointment_letter"
            else "Please sign below to accept this offer and bring a copy on your first day."
        ),
        Spacer(1, 4),
        KeepTogether(
            [
                _signature(
                    safe(e["name"]),
                    p["letterhead"].get("signatory_name"),
                    p["letterhead"].get("signatory_title"),
                )
            ]
        ),
    ]
    return out


def _payslip(letter, p) -> list:
    e, pay, per = p["employee"], p["payment"], p["period"]
    att = p.get("attendance", {})
    worked = (
        f"present {att.get('present', 0)}, half days {att.get('half-day', 0)}, "
        f"leave {att.get('leave', 0)}, absent {att.get('absent', 0)}"
    )
    earn = [
        [safe(r["label"]), safe(r.get("detail")), money(r["amount"])]
        for r in p["earnings"]
    ]
    ded = [[safe(r["label"]), "", money(r["amount"])] for r in p["deductions"]]
    totals = [("Gross earnings", money(p["gross"]))]
    totals += [
        ("Less: " + safe(r["label"]), "- " + money(r["amount"]))
        for r in p["deductions"]
    ]
    totals += [("Net pay", money(p["net"]))]
    return [
        _kv(
            [
                ("Payslip no.", safe(letter.number)),
                ("Paid on", day(pay["paid_on"])),
                ("Period", f"{day(per['from'])} to {day(per['to'])}"),
            ]
        ),
        Spacer(1, 8),
        _kv(
            [
                ("Name", safe(e["name"])),
                ("Staff no.", safe(e["staff_code"])),
                ("Position", safe(e["designation"])),
                ("Pay type", safe(str(e["pay_type"]).title())),
                ("Attendance", safe(worked)),
            ]
        ),
        Spacer(1, 8),
        _grid(
            ["Earnings", "Details", "Amount"],
            earn + ded,
            [66 * mm, 66 * mm, 34 * mm],
            right_cols=(2,),
        ),
        Spacer(1, 4),
        _totals(totals),
        Spacer(1, 6),
        P(
            f"Net pay in words: {safe(amount_in_words(p['net'].replace(',', '')))}",
            "small",
        ),
        P(
            f"Paid by {method_word(pay.get('method'))}"
            + (f", reference {safe(pay['reference'])}" if pay.get("reference") else ""),
            "small",
        ),
    ]


def _experience_letter(letter, p) -> list:
    e, head = p["employee"], p["letterhead"]["name"]
    out = [
        _kv([("Letter no.", safe(letter.number)), ("Date", day(letter.issued_on))]),
        Spacer(1, 10),
        P(
            f"This is to certify that <b>{safe(e['name'])}</b> (staff no. {safe(e['staff_code'])}) "
            f"worked with {safe(head)} as <b>{safe(e['designation'])}</b> from "
            f"{day(p['joining_date'])} to {day(p['last_working_date'])}, "
            f"and is relieved of duty with effect from the close of {day(p['last_working_date'])}."
        ),
    ]
    if p.get("remarks"):
        out += [Spacer(1, 8), P(safe(p["remarks"]))]
    out += _notes(p)
    return out + _sign_off(p)


def _opening(letter) -> list:
    return [
        _kv([("Letter no.", safe(letter.number)), ("Date", day(letter.issued_on))]),
        Spacer(1, 10),
    ]


def _salary_certificate(letter, p) -> list:
    e, head = p["employee"], p["letterhead"]["name"]
    left = p.get("last_working_date")
    worked = (
        f"worked with {safe(head)} as <b>{safe(e['designation'])}</b> from {day(p['joining_date'])} to {day(left)}"
        if left
        else f"has been working with {safe(head)} as <b>{safe(e['designation'])}</b> since {day(p['joining_date'])}"
    )
    out = _opening(letter) + [
        P(
            f"This is to certify that <b>{safe(e['name'])}</b> (staff no. {safe(e['staff_code'])}) {worked}. "
            f"Their gross pay {'was' if left else 'is'} <b>{money(p['pay_amount'])}</b> {safe(p['pay_unit'])}."
        ),
    ]
    if p.get("purpose"):
        out += [Spacer(1, 8), P(f"Given at their request for: {safe(p['purpose'])}.")]
    return out + _notes(p) + _sign_off(p)


def _salary_revision(letter, p) -> list:
    e = p["employee"]
    out = _opening(letter) + [
        *_party(p, "To"),
        P(
            f"Dear {safe(e['name'])}, we are pleased to tell you that from <b>{day(p['effective_from'])}</b> "
            f"your pay as {safe(e['designation'])} is <b>{money(p['new_amount'])}</b> {safe(p['pay_unit'])}."
        ),
        Spacer(1, 8),
        P("All other terms of your employment stay the same. Thank you for your work."),
    ]
    return out + _notes(p) + _sign_off(p)


def _warning_letter(letter, p) -> list:
    e = p["employee"]
    when = f" on {day(p['incident_date'])}" if p.get("incident_date") else ""
    out = _opening(letter) + [
        *_party(p, "To"),
        P(
            f"Dear {safe(e['name'])}, this letter is a warning about what happened{when}:"
        ),
        Spacer(1, 6),
        P(safe(p["incident"])),
    ]
    if p.get("expected"):
        out += [Spacer(1, 8), P(f"What we expect from now on: {safe(p['expected'])}")]
    out += [
        Spacer(1, 8),
        P(
            "You may give your side in writing within 7 days. Please sign to say you have received this letter."
        ),
    ]
    out += _notes(p)
    head = p["letterhead"]
    signed = _signature(safe(e["name"]), head.get("signatory_name"), head.get("signatory_title"))  # fmt: skip
    return out + [Spacer(1, 14), KeepTogether([signed])]


def _registration_details(letter, p) -> list:
    e = p["employee"]
    fields = [
        ("Name", safe(e["name"])),
        ("Staff no.", safe(e["staff_code"])),
        ("Designation", safe(e["designation"])),
        ("Joining date", day(p["joining_date"]) if p.get("joining_date") else "-"),
        ("Date of birth", day(p["date_of_birth"]) if p.get("date_of_birth") else "-"),
        ("Gender", safe(p.get("gender"))),
        ("Father or spouse", safe(p.get("father_or_spouse"))),
        ("Marital status", safe(p.get("marital_status"))),
        ("Mobile", safe(e.get("phone"))),
        ("Address", safe(e.get("address"))),
        ("Aadhaar", safe(p.get("aadhaar"))),
        ("PAN", safe(p.get("pan"))),
        ("UAN (PF)", safe(p.get("uan"))),
        ("ESI number", safe(p.get("esi_number"))),
        ("Bank account", safe(p.get("bank_account_number"))),
        ("IFSC", safe(p.get("ifsc"))),
        ("Nominee", safe(p.get("nominee_name"))),
        ("Nominee relation", safe(p.get("nominee_relation"))),
        (
            "Nominee born",
            day(p["nominee_date_of_birth"]) if p.get("nominee_date_of_birth") else "-",
        ),
    ]
    out = _opening(letter) + [
        P("For entering on the ESIC and EPFO portals. Keep this sheet private."),
        Spacer(1, 6),
        _kv(fields),
    ]
    out += _notes(p)
    signed = _signature(safe(e["name"]), None, "Checked by")
    return out + [Spacer(1, 14), KeepTogether([signed])]


def _resignation_acceptance(letter, p) -> list:
    e = p["employee"]
    last = day(p["last_working_date"])
    out = _opening(letter) + [
        *_party(p, "To"),
        P(
            f"Dear {safe(e['name'])}, we have your resignation dated {day(p['resigned_on'])} "
            f"from the post of {safe(e['designation'])}, and we accept it. "
            f"Your last working day is <b>{last}</b>."
        ),
        Spacer(1, 8),
        P(
            "Before you leave, please hand over your work and return any tools, keys and "
            "your ID card. Your final wages are due within two working days of your last "
            "working day."
        ),
        Spacer(1, 8),
        P("Thank you for your work, and we wish you well."),
    ]
    return out + _notes(p) + _sign_off(p)


def _staff_block(letter, p) -> list:
    e = p["employee"]
    rows = [
        ("No.", safe(letter.number)),
        ("Date", day(letter.issued_on)),
        ("Name", safe(e["name"])),
        ("Staff no.", safe(e["staff_code"])),
        ("Position", safe(e["designation"])),
    ]
    if p.get("joining_date"):
        rows.append(("Joined", day(p["joining_date"])))
    if p.get("last_working_date"):
        rows.append(("Last working day", day(p["last_working_date"])))
    return [_kv(rows), Spacer(1, 8)]


def _both_sign(p) -> list:
    e, head = p["employee"], p["letterhead"]
    signed = _signature(safe(e["name"]), head.get("signatory_name"), head.get("signatory_title"))  # fmt: skip
    return [Spacer(1, 10), KeepTogether([signed])]


def _exit_checklist(letter, p) -> list:
    rows = [[str(i), safe(item), ""] for i, item in enumerate(p["items"], 1)]
    out = _staff_block(letter, p) + [
        _grid(["#", "To be done", "Done"], rows, [10 * mm, 132 * mm, 24 * mm]),
        Spacer(1, 8),
        P("What happens next", "label"),
        P(
            "1. Your final wages are due within two working days of your last working day.<br/>"
            "2. You get a settlement statement showing how the amount was worked out.<br/>"
            "3. If you have PF, your account number (UAN) stays yours: move it to your next "
            "job, or claim it on the EPFO member site.<br/>"
            "4. Give us your current phone number and address so later papers reach you.",
            "small",
        ),
    ]
    return out + _notes(p) + _both_sign(p)


def _final_settlement(letter, p) -> list:
    rows = [["Wages not yet paid", "", money(p["pending_daily"])]]
    rows += [
        [safe(r["label"]), safe(r["detail"]), money(r["amount"])] for r in p["extras"]
    ]
    out = _staff_block(letter, p) + [
        _grid(
            ["Still to be paid", "Details", "Amount"],
            rows,
            [66 * mm, 66 * mm, 34 * mm],
            right_cols=(2,),
        ),
        Spacer(1, 4),
        _totals(
            [
                ("Total", money(p["gross"])),
                ("Less: advance taken back", "- " + money(p["advance_taken_back"])),
                ("Balance payable", money(p["net"])),
            ]
        ),
        Spacer(1, 6),
        P(f"Balance in words: {safe(amount_in_words(p['net']))}", "small"),
    ]
    if Decimal(p["advance_still_owed"]) > 0:
        out.append(
            P(f"Advance still to be returned to us: {money(p['advance_still_owed'])}")
        )
    if p["paid"]:
        paid = [
            [
                day(x["paid_on"]),
                method_word(x["method"])
                + (f", {safe(x['reference'])}" if x.get("reference") else ""),
                money(x["gross"]),
                money(x["deductions"]),
                money(x["amount"]),
            ]
            for x in p["paid"]
        ]
        out += [
            Spacer(1, 10),
            P("Already paid for the period up to the last working day", "label"),
            _grid(
                ["Paid on", "How", "Earned", "Advance", "Paid"],
                paid,
                [28 * mm, 54 * mm, 28 * mm, 28 * mm, 28 * mm],
                right_cols=(2, 3, 4),
            ),
        ]
    return out + _notes(p) + _both_sign(p)


BODIES = {
    "resignation_acceptance": _resignation_acceptance,
    "exit_checklist": _exit_checklist,
    "final_settlement": _final_settlement,
    "appointment_letter": _offer_letter,
    "salary_certificate": _salary_certificate,
    "salary_revision": _salary_revision,
    "warning_letter": _warning_letter,
    "registration_details": _registration_details,
    "offer_letter": _offer_letter,
    "payslip": _payslip,
    "experience_letter": _experience_letter,
    "quotation": _quotation,
    "order_confirmation": _order_confirmation,
    "purchase_receipt": _purchase_receipt,
    "purchase_order": _purchase_order,
    "completion_certificate": _completion_certificate,
}


# -------------------------------------------------------------------- seal
class Seal(Flowable):
    """The shop's round seal: its name around the logo (the company seal), or around the
    words in `middle`. It is a picture of a rubber stamp, not a cryptographic signature.
    """

    def __init__(
        self, name, middle="", bottom=WEBSITE, colour=BROWN, size=28 * mm, align="RIGHT"
    ):
        super().__init__()
        self.name, self.hAlign = name, align
        self.middle, self.bottom, self.colour = middle, bottom, colour
        self.width = self.height = size

    def wrap(self, *_):
        return self.width, self.height

    def _around(self, text, radius, top):
        """Write text along the ring, upright, centred at the top or the bottom."""
        c, size, gap = self.canv, 7.0, 0.5
        while True:
            widths = [stringWidth(ch, "Helvetica-Bold", size) + gap for ch in text]
            if sum(widths) / radius <= math.radians(200) or size <= 4:
                break
            size -= 0.25
        way = -1 if top else 1
        angle = math.radians(90 if top else 270) - way * sum(widths) / radius / 2
        c.setFont("Helvetica-Bold", size)
        for ch, w in zip(text, widths, strict=True):
            a = angle + way * w / radius / 2
            c.saveState()
            c.translate(radius * math.cos(a), radius * math.sin(a))
            c.rotate(math.degrees(a) + (-90 if top else 90))
            c.drawCentredString(0, 0, ch)
            c.restoreState()
            angle += way * w / radius

    def draw(self):
        c, r = self.canv, self.width / 2
        c.saveState()
        c.translate(r, r)
        if not self.middle and os.path.exists(LOGO_PATH):
            h = r * 1.25
            c.drawImage(LOGO_PATH, -h * LOGO_RATIO / 2, -h / 2, width=h * LOGO_RATIO, height=h, mask="auto")  # fmt: skip
        c.setStrokeColor(self.colour)
        c.setFillColor(self.colour)
        for ring, line in ((0.97, 1.4), (0.73, 0.6)):
            c.setLineWidth(line)
            c.circle(0, 0, r * ring)
        self._around(self.name.upper(), r * 0.785, True)
        self._around(self.bottom, r * 0.915, False)
        if self.middle:
            size = 9.0
            while stringWidth(self.middle, "Helvetica-Bold", size) > r * 1.3:
                size -= 0.25
            c.setFont("Helvetica-Bold", size)
            c.drawCentredString(0, -size / 3, self.middle)
        c.restoreState()


class Stamp(Flowable):
    """A rectangular status stamp, such as PAID or CANCELLED."""

    def __init__(self, name, word, colour):
        super().__init__()
        self.name, self.word, self.colour, self.hAlign = name, word, colour, "LEFT"
        self.width, self.height = 48 * mm, 17 * mm

    def wrap(self, *_):
        return self.width, self.height

    def draw(self):
        c, w, h = self.canv, self.width, self.height
        c.saveState()
        c.setStrokeColor(self.colour)
        c.setFillColor(self.colour)
        c.setLineWidth(1.8)
        c.roundRect(0, 0, w, h, 2.5 * mm)
        c.setLineWidth(0.5)
        c.roundRect(1.2 * mm, 1.2 * mm, w - 2.4 * mm, h - 2.4 * mm, 1.8 * mm)
        c.setFont("Helvetica-Bold", 7)
        c.drawCentredString(w / 2, h - 5.5 * mm, self.name.upper())
        c.setFont("Helvetica-Bold", 15)
        c.drawCentredString(w / 2, 4 * mm, self.word)
        c.restoreState()


def _seal_for(kind, name) -> Seal:
    """Letters about a person's job carry the proprietor's seal, the rest the company's."""
    if kind in (
        "offer_letter",
        "experience_letter",
        "appointment_letter",
        "salary_certificate",
        "salary_revision",
        "warning_letter",
        "resignation_acceptance",
        "final_settlement",
    ):
        return Seal(name, "PROPRIETOR", "AUTHORISED SIGNATORY", BLUE)
    return Seal(name)


# -------------------------------------------------------------------- page
FOOT = (
    "System generated document, no signature required unless a signature line is shown."
)


def _page(head, number, voided=False, foot=FOOT):
    """The letterhead and footer, drawn on every page of every document."""

    def draw(canvas, doc):
        width, height = A4
        canvas.saveState()
        top = height - 9 * mm
        logo_h = 31 * mm
        text_x = 18 * mm
        if os.path.exists(LOGO_PATH):
            canvas.drawImage(LOGO_PATH, 18 * mm, top - logo_h, width=logo_h * LOGO_RATIO, height=logo_h, mask="auto")  # fmt: skip
            text_x += logo_h * LOGO_RATIO + 6 * mm
        y = top - 9 * mm
        canvas.setFillColor(BROWN)
        canvas.setFont("Helvetica-Bold", 18)
        canvas.drawString(text_x, y, head["name"])
        canvas.setFont("Helvetica-Oblique", 9)
        canvas.setFillColor(GOLD)
        if head.get("tagline"):
            y -= 5.5 * mm
            canvas.drawString(text_x, y, head["tagline"])
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 8.5)
        lines = [
            part
            for line in contact_lines(head)
            for part in simpleSplit(line, "Helvetica", 8.5, width - 18 * mm - text_x)
        ]
        for line in lines[:4]:  # what fits above the rule
            y -= 4.2 * mm
            canvas.drawString(text_x, y, line)
        canvas.setStrokeColor(GOLD)
        canvas.setLineWidth(1.2)
        canvas.line(18 * mm, height - 42 * mm, width - 18 * mm, height - 42 * mm)

        canvas.setStrokeColor(colors.HexColor("#E6D9C2"))
        canvas.setLineWidth(0.5)
        canvas.line(18 * mm, 18 * mm, width - 18 * mm, 18 * mm)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 7.5)
        note = head.get("footer_note") or ""
        canvas.drawString(18 * mm, 13.5 * mm, note[:120])
        canvas.drawString(18 * mm, 9.5 * mm, foot)
        canvas.drawRightString(width - 18 * mm, 13.5 * mm, number)
        canvas.drawRightString(width - 18 * mm, 9.5 * mm, f"Page {doc.page}")
        if voided:
            canvas.translate(width / 2, height / 2)
            canvas.rotate(40)
            canvas.setFillColor(colors.Color(0.7, 0.15, 0.12, alpha=0.18))
            canvas.setFont("Helvetica-Bold", 120)
            canvas.drawCentredString(0, 0, "VOID")
        canvas.restoreState()

    return draw


def document(head, number, title, story, subject="", voided=False) -> bytes:
    """An A4 PDF on the letterhead: the title, then `story`."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=48 * mm,
        bottomMargin=24 * mm,
        title=f"{number} {subject}".strip(),
        author=head["name"],
    )
    page = _page(head, number, voided)
    doc.build(
        [P(title, "title"), Spacer(1, 10)] + story,
        onFirstPage=page,
        onLaterPages=page,
    )
    return buf.getvalue()


def render(letter) -> bytes:
    """The PDF of a letter, from its stored snapshot."""
    p = letter.payload
    voided = letter.status == "void"
    story = []
    if voided:
        reason = safe(letter.void_reason, "no reason given")
        story += [P(f"VOID: this letter was cancelled. Reason: {reason}", "void"), Spacer(1, 8)]  # fmt: skip
    story += BODIES[letter.kind](letter, p)
    if not voided:  # a cancelled letter must not look like a live one
        seal = _seal_for(letter.kind, p["letterhead"]["name"])
        if isinstance(story[-1], KeepTogether):  # never alone on the next page
            story[-1] = KeepTogether([*story[-1]._content, seal])
        else:
            story += [Spacer(1, 8), seal]
    return document(
        p["letterhead"],
        letter.number,
        TITLES[letter.kind],
        story,
        letter.subject,
        voided,
    )
