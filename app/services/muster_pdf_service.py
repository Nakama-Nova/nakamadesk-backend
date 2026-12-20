"""The month's muster roll and wage register for the casual labour at one place.

Two tables on the letterhead: who worked which day (the muster roll, in two halves of the
month so the day boxes stay readable) and what each was earned, paid and is still owed
(the wage register, with a column to sign or put a thumb mark).
"""

import calendar
from collections import defaultdict
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import Spacer, Table, TableStyle

from app.models.labour import CasualDay, CasualPayment, CasualWorker
from app.services import report_pdf
from app.services.letter_pdf_service import BROWN, WARM, P, safe
from app.services.letter_service import get_profile

W = report_pdf.W
FRACTION = {Decimal("0.5"): "½", Decimal("1"): "P"}


def _mark(portion) -> str:
    portion = Decimal(portion).normalize()
    return FRACTION.get(portion, f"{portion:f}")


def _money(v) -> str:
    return f"{Decimal(v):,.2f}"


def _days(v) -> str:
    return f"{Decimal(v).normalize():f}"


def _grid(header, rows, widths, left_cols=(1,)) -> Table:
    """A tight grid: the shared table keeps wide padding, too wide for a box per day."""
    style = [
        ("FONT", (0, 0), (-1, -1), "Helvetica", 7.5),
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.5),
        ("BACKGROUND", (0, 0), (-1, 0), BROWN),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, WARM]),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#CDB892")),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 1.5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 1.5),
    ]
    for c in left_cols:
        style.append(("ALIGN", (c, 1), (c, -1), "LEFT"))
    t = Table([header] + rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
    t.setStyle(TableStyle(style))
    return t


def _muster(workers, by_day, first: int, last: int) -> Table:
    scale = W / mm
    box = 5.4
    name = scale - 8 - box * (last - first + 1) - 12
    widths = [8 * mm, name * mm] + [box * mm] * (last - first + 1) + [12 * mm]
    header = ["No.", "Name"] + [str(d) for d in range(first, last + 1)] + ["Days"]
    rows = []
    for n, w in enumerate(workers, 1):
        days = by_day[w.id]
        total = sum(
            (days.get(d, Decimal(0)) for d in range(first, last + 1)), Decimal(0)
        )
        cells = [_mark(days[d]) if d in days else "" for d in range(first, last + 1)]
        rows.append([str(n), P(safe(w.name)), *cells, _days(total)])
    return _grid(header, rows, widths)


STAFF_MARK = {
    "present": "P",
    "half-day": "½",
    "half_day": "½",
    "leave": "L",
    "absent": "A",
}


def render_staff(db, rows, year: int, month: int, printed_by: str, printed_on) -> bytes:
    """The month's muster roll of salaried staff, from their attendance. `rows` are the
    Attendance rows of the month already narrowed to what the reader may see."""
    from app.models.user import User

    last = calendar.monthrange(year, month)[1]
    by_day = defaultdict(dict)
    count = defaultdict(lambda: defaultdict(Decimal))
    for r in rows:
        key = r.status.lower()
        by_day[r.user_id][r.date.day] = STAFF_MARK.get(key, "?")
        count[r.user_id][STAFF_MARK.get(key, "?")] += 1
    people = (
        db.query(User)
        .filter(User.id.in_(list(by_day)))
        .order_by(User.full_name, User.username)
        .all()
        if by_day
        else []
    )
    scale = W / mm

    def half(first, final):
        n = final - first + 1
        widths = [8 * mm, (scale - 8 - 5.4 * n) * mm] + [5.4 * mm] * n
        header = ["No.", "Name"] + [str(d) for d in range(first, final + 1)]
        body = [
            [str(i), P(safe(u.full_name or u.username))]
            + [by_day[u.id].get(d, "") for d in range(first, final + 1)]
            for i, u in enumerate(people, 1)
        ]
        return _grid(header, body, widths)

    title = f"Staff muster roll - {calendar.month_name[month]} {year}"
    story = [
        P("STAFF MUSTER ROLL", "title"),
        Spacer(1, 6),
        report_pdf.facts(
            [
                ("Month", f"{calendar.month_name[month]} {year}"),
                ("People", str(len(people))),
            ]
        ),
    ]
    if not people:
        story += report_pdf.heading(
            "Muster roll", P("No attendance was recorded in this month.", "small")
        )
    else:
        story += report_pdf.heading("Muster roll, 1 to 15", half(1, 15))
        story += report_pdf.heading(f"Muster roll, 16 to {last}", half(16, last))
        story.append(P("P = present, ½ = half day, L = leave, A = absent.", "small"))
        head = ["No.", "Name", "Present", "Half days", "Leave", "Absent", "Signature"]
        widths = [8, scale - 8 - 16 - 16 - 14 - 14 - 34, 16, 16, 14, 14, 34]
        summary = [
            [
                str(i),
                P(safe(u.full_name or u.username)),
                _days(count[u.id]["P"]),
                _days(count[u.id]["½"]),
                _days(count[u.id]["L"]),
                _days(count[u.id]["A"]),
                "",
            ]
            for i, u in enumerate(people, 1)
        ]
        story += report_pdf.heading(
            "Month totals", _grid(head, summary, [w * mm for w in widths])
        )
    story += [
        Spacer(1, 16),
        report_pdf.KeepTogether(
            report_pdf.signatures(("Checked by",), printed_by, None, printed_on)
        ),
    ]
    return report_pdf.build(story, title, "Staff muster", get_profile(db))


def render(db, place, year: int, month: int, printed_by: str, printed_on) -> bytes:
    first, last = date_range(year, month)
    start, end = f"{year}-{month:02d}-01", f"{year}-{month:02d}-{last:02d}"
    days = (
        db.query(CasualDay)
        .filter(
            CasualDay.place_id == place.id,
            CasualDay.work_date >= start,
            CasualDay.work_date <= end,
        )
        .all()
    )
    ids = {d.worker_id for d in days}
    workers = (
        db.query(CasualWorker)
        .filter(CasualWorker.id.in_(ids))
        .order_by(CasualWorker.name)
        .all()
        if ids
        else []
    )
    by_day = defaultdict(dict)
    earned, unpaid = defaultdict(Decimal), defaultdict(Decimal)
    for d in days:
        by_day[d.worker_id][d.work_date.day] = d.portion
        earned[d.worker_id] += d.amount
        if d.payment_id is None:
            unpaid[d.worker_id] += d.amount
    paid = defaultdict(Decimal)
    for p in db.query(CasualPayment).filter(
        CasualPayment.place_id == place.id,
        CasualPayment.paid_on >= start,
        CasualPayment.paid_on <= end,
        CasualPayment.voided_at.is_(None),
    ):
        paid[p.worker_id] += p.amount

    title = f"Muster roll and wage register - {calendar.month_name[month]} {year}"
    story = [
        P("MUSTER ROLL AND WAGE REGISTER", "title"),
        Spacer(1, 6),
        report_pdf.facts(
            [
                ("Place", safe(place.name)),
                ("Month", f"{calendar.month_name[month]} {year}"),
                ("Workers", str(len(workers))),
            ]
        ),
    ]
    if not workers:
        story += report_pdf.heading(
            "Muster roll", P("Nobody was marked at this place in this month.", "small")
        )
    else:
        story += report_pdf.heading(
            "Muster roll, 1 to 15", _muster(workers, by_day, 1, 15)
        )
        story += report_pdf.heading(
            f"Muster roll, 16 to {last}", _muster(workers, by_day, 16, last)
        )
        story.append(
            P(
                "P = full day, ½ = half day, other figures = days worked that day.",
                "small",
            )
        )
        rows, total = [], defaultdict(Decimal)
        for n, w in enumerate(workers, 1):
            worked = sum(by_day[w.id].values(), Decimal(0))
            row = [worked, earned[w.id], paid[w.id], unpaid[w.id]]
            for k, v in zip("wepu", row, strict=False):
                total[k] += v
            rows.append(
                [
                    str(n),
                    P(safe(w.name)),
                    _days(worked),
                    _money(w.day_rate),
                    _money(earned[w.id]),
                    _money(paid[w.id]),
                    _money(unpaid[w.id]),
                    "",
                ]
            )
        rows.append(
            [
                "",
                P("<b>Total</b>"),
                _days(total["w"]),
                "",
                _money(total["e"]),
                _money(total["p"]),
                _money(total["u"]),
                "",
            ]
        )
        scale = W / mm
        widths = [8, scale - 8 - 14 - 20 - 24 - 24 - 24 - 34, 14, 20, 24, 24, 24, 34]
        header = [
            "No.",
            "Name",
            "Days",
            "Day rate",
            "Earned",
            "Paid this month",
            "Still due",
            "Signature / thumb",
        ]
        story += report_pdf.heading(
            "Wage register", _grid(header, rows, [w * mm for w in widths])
        )
        story.append(
            P(
                "Earned includes any extra added to a day. Still due is unpaid days in this month.",
                "small",
            )
        )
    story += [
        Spacer(1, 16),
        report_pdf.KeepTogether(
            report_pdf.signatures(("Checked by",), printed_by, None, printed_on)
        ),
    ]
    return report_pdf.build(story, title, "Muster roll", get_profile(db))


def date_range(year: int, month: int):
    return 1, calendar.monthrange(year, month)[1]
