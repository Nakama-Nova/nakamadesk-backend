"""
The two files a shop uploads every month, built from the salary structures and the
attendance book: the ESIC contribution sheet and the EPFO ECR text file.

Nothing is sent anywhere: the owner downloads the file, checks it and uploads it on the
government portal.
"""

import calendar
import csv
import io
import math
from datetime import date
from typing import Dict, List

from sqlalchemy.orm import Session

from app.models.office import StaffDetails
from app.models.statutory import SalaryStructure
from app.models.user import User
from app.services import statutory_service as svc

ESI_COLUMNS = [
    "IP Number",
    "IP Name",
    "No of Days for which wages paid/payable during the month",
    "Total Monthly Wages",
    "Reason Code for Zero workings days",
    "Last Working Day",
]
# ESIC's own codes for a month with no paid day
NO_REASON, ON_LEAVE, LEFT_SERVICE = 0, 1, 2


def month_rows(db: Session, year: int, month: int) -> List[Dict]:
    """Everyone who was on the staff that month with a salary structure, and what it works out to."""
    basis = calendar.monthrange(year, month)[1]
    first, last = date(year, month, 1), date(year, month, basis)
    rates = svc.rates_on(db, first)
    details = {d.user_id: d for d in db.query(StaffDetails).all()}
    out = []
    for person in db.query(User).order_by(User.full_name, User.username).all():
        left = person.last_working_date
        if person.joining_date and person.joining_date > last:
            continue
        if (left and left < first) or (not left and not person.is_active):
            continue
        st = svc.structure_on(db, person.id, last)
        if not st:
            continue
        paid = svc.days_paid(db, person.id, year, month)
        pay = svc.compute(
            {c.name: getattr(st, c.name) for c in SalaryStructure.__table__.columns},
            paid,
            basis,
            month,
            rates,
            svc.slabs_on(db, st.pt_state, first),
            svc.esi_carried(db, person.id, year, month),
        )
        d = details.get(person.id)
        out.append(
            {
                "user_id": person.id,
                "name": person.full_name or person.username,
                "uan": (d.uan if d else None) or None,
                "esi_number": (d.esi_number if d else None) or None,
                "basis_days": basis,
                "paid_days": paid,
                "left_on": left if left and left <= last else None,
                "pay": pay,
                "pf_wage_capped": min(pay["pf"]["wage"], rates["pf.wage_ceiling"]),
                "pf_applies": bool(st.pf_applicable),
            }
        )
    return out


def summary(db: Session, year: int, month: int) -> Dict:
    """What the two files will hold, and who is left out for want of a number."""
    rows = month_rows(db, year, month)
    esi = [r for r in rows if r["pay"]["esi"]["applies"] or _esi_zero(r)]
    pf = [r for r in rows if r["pf_applies"]]
    return {
        "month": f"{year}-{month:02d}",
        "esi_people": sum(1 for r in esi if r["esi_number"]),
        "esi_wages": sum((r["pay"]["esi"]["wage"] for r in esi if r["esi_number"]), 0),
        "esi_employee": sum(
            (r["pay"]["esi"]["employee"] for r in esi if r["esi_number"]), 0
        ),
        "esi_employer": sum(
            (r["pay"]["esi"]["employer"] for r in esi if r["esi_number"]), 0
        ),
        "pf_people": sum(1 for r in pf if r["uan"]),
        "pf_employee": sum((r["pay"]["pf"]["employee"] for r in pf if r["uan"]), 0),
        "pf_employer": sum(
            (
                r["pay"]["pf"]["employer_eps"] + r["pay"]["pf"]["employer_epf"]
                for r in pf
                if r["uan"]
            ),
            0,
        ),
        "missing_esi_number": [r["name"] for r in esi if not r["esi_number"]],
        "missing_uan": [r["name"] for r in pf if not r["uan"]],
        # nobody marked present: usually attendance not filled in yet
        "no_days_marked": [r["name"] for r in rows if not r["paid_days"]],
    }


def _esi_zero(row: Dict) -> bool:
    """A registered person with no paid day is still reported, with a reason."""
    return bool(row["esi_number"]) and not row["paid_days"]


def _cell(text: str) -> str:
    """A name must not be read as a formula by the spreadsheet that opens the file."""
    text = " ".join(str(text).split())
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def esi_csv(db: Session, year: int, month: int) -> str:
    buf = io.StringIO()
    out = csv.writer(buf, lineterminator="\r\n")
    out.writerow(ESI_COLUMNS)
    for r in month_rows(db, year, month):
        if not r["esi_number"] or not (r["pay"]["esi"]["applies"] or _esi_zero(r)):
            continue
        days = math.ceil(r["paid_days"])  # ESIC takes whole days, a part day counts
        reason = ""
        if not days:
            reason = LEFT_SERVICE if r["left_on"] else NO_REASON
        out.writerow(
            [
                r["esi_number"],
                _cell(r["name"]),
                days,
                int(r["pay"]["gross"]),
                reason,
                r["left_on"].strftime("%d/%m/%Y") if r["left_on"] else "",
            ]
        )
    return buf.getvalue()


def ecr_text(db: Session, year: int, month: int) -> str:
    """EPFO's ECR: one line a member, fields joined by #~#, whole rupees."""
    lines = []
    for r in month_rows(db, year, month):
        if not r["pf_applies"] or not r["uan"]:
            continue
        pf = r["pay"]["pf"]
        fields = [
            r["uan"],
            " ".join(r["name"].replace("#~#", " ").split()),
            int(r["pay"]["gross"]),
            int(pf["wage"]),  # EPF wages
            int(r["pf_wage_capped"]),  # pension wages
            int(r["pf_wage_capped"]),  # insurance (EDLI) wages
            int(pf["employee"]),
            int(pf["employer_eps"]),
            int(pf["employer_epf"]),
            r["basis_days"] - math.ceil(r["paid_days"]),  # days without pay
            0,  # refund of advances
        ]
        lines.append("#~#".join(str(f) for f in fields))
    return "".join(line + "\r\n" for line in lines)
