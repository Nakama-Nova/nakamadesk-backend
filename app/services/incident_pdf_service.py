"""The accident register as an A4 PDF on the letterhead: one row per incident."""

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import Spacer, Table, TableStyle

from app.services import report_pdf
from app.services.letter_pdf_service import BROWN, WARM, P, day, safe
from app.services.letter_service import get_profile

KINDS = {
    "injury": "Injury",
    "near_miss": "Near miss",
    "property_damage": "Damage",
    "other": "Other",
}
SEVERITY = {
    "none": "No harm",
    "first_aid": "First aid",
    "medical": "Medical care",
    "hospital": "Hospital",
    "fatal": "Fatal",
}


def _small(text) -> P:
    return P(f"<font size=7.5>{text}</font>")


def render(db, rows, places, first, last, printed_by, printed_on) -> bytes:
    scale = report_pdf.W / mm
    widths = [18, 22, 30, 52, 30, scale - 152]
    header = [
        "No. / date",
        "Where",
        "Who",
        "What happened",
        "Treatment, days lost",
        "Action, status",
    ]
    data = [[_small(f"<b>{h}</b>") for h in header]]
    for r in rows:
        who = safe(r.person_name) + (
            f"<br/>{safe(r.person_role)}" if r.person_role else ""
        )
        what = f"<b>{KINDS.get(r.kind, r.kind)}, {SEVERITY.get(r.severity, r.severity)}</b><br/>{safe(r.what_happened)}"
        if r.injury:
            what += f"<br/>Injury: {safe(r.injury)}"
        cure = safe(r.treatment, "") + f"<br/>Days lost: {r.days_lost}"
        if r.reported_to:
            cure += f"<br/>Told: {safe(r.reported_to)}"
        act = safe(r.corrective_action, "")
        act += f"<br/><b>{'Closed ' + day(r.closed_on) if r.status == 'closed' else 'Open'}</b>"
        data.append(
            [
                _small(
                    f"{safe(r.number)}<br/>{day(r.occurred_on)}<br/>{safe(r.occurred_time, '')}"
                ),
                _small(safe(places.get(r.place_id), "-")),
                _small(who),
                _small(what),
                _small(cure),
                _small(act),
            ]
        )
    table = Table(data, colWidths=[w * mm for w in widths], repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), WARM),
                ("TEXTCOLOR", (0, 0), (-1, 0), BROWN),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#CDB892")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    open_count = sum(1 for r in rows if r.status != "closed")
    story = [
        P("ACCIDENT REGISTER", "title"),
        Spacer(1, 6),
        report_pdf.facts(
            [
                ("From", day(first)),
                ("To", day(last)),
                ("Incidents", f"{len(rows)} ({open_count} still open)"),
                ("Days lost", str(sum(r.days_lost for r in rows))),
            ]
        ),
        *report_pdf.heading(
            "Entries",
            table if rows else P("Nothing was recorded in these dates.", "small"),
        ),
        Spacer(1, 16),
        report_pdf.KeepTogether(
            report_pdf.signatures(("Checked by",), printed_by, None, printed_on)
        ),
    ]
    return report_pdf.build(
        story, "Accident register", "Accident register", get_profile(db)
    )
