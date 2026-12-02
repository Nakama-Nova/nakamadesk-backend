"""Monthly statutory pay: PF, ESI and professional tax from a salary structure and the days worked.

compute() is pure: the rates come in as plain dicts, so it is tested without a database and
an old month can be recomputed with the rates it used. Money is rounded the way the offices
round it: PF to the nearest rupee, ESI always up to the next rupee.

NOT here yet: income tax (TDS), gratuity, bonus, overtime wages, the ECR / ESIC files and
Forms. The rates seeded by the migration must be confirmed by the accountant before use.
"""

import calendar
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.models.attendance import Attendance
from app.models.statutory import PtSlab, SalaryStructure, StatutoryRate

HUNDRED = Decimal(100)


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def rupee(v) -> Decimal:
    """Nearest rupee, halves up."""
    return _d(v).quantize(Decimal(1), rounding=ROUND_HALF_UP)


def rupee_up(v) -> Decimal:
    """Next rupee up (how ESI contributions are rounded)."""
    return _d(v).quantize(Decimal(1), rounding=ROUND_CEILING)


def pt_for(slabs: List[dict], gross, month: int) -> Decimal:
    """Professional tax for this gross: the slab it falls in (February may differ)."""
    return pt_detail(slabs, gross, month)[0]


def pt_detail(slabs: List[dict], gross, month: int):
    """(tax, estimated). A half-yearly state (Tamil Nadu) taxes the half year's pay once, in its
    collection months; the other months' pay is not in the picture, so this month's pay times the
    months in the period stands in for it, and estimated says so."""
    g = _d(gross)
    for s in slabs:
        months = int(s.get("period_months") or 1)
        if months > 1:
            collect = [m.strip() for m in (s.get("collect_months") or "").split(",")]
            if str(month) not in collect:
                continue  # not a collection month: nothing to take now
            basis = g * months
        else:
            basis = g
        top = s.get("max_amount")
        if _d(s["min_amount"]) <= basis and (top is None or basis <= _d(top)):
            if month == 2 and s.get("feb_amount") is not None:
                return _d(s["feb_amount"]), False
            return _d(s["amount"]), months > 1
    return Decimal(0), False


def compute(
    structure: dict,
    paid_days,
    basis_days: int,
    month: int,
    rates: Dict[str, Decimal],
    pt_slabs: List[dict],
) -> dict:
    """The month's pay for one person.

    structure: basic, da, hra, other_allowance (full-month amounts) and the switches
    pf_applicable, pf_on_full_wage, esi_applicable. paid_days over basis_days prorates every
    component. rates: "pf.employee_pct", "esi.wage_ceiling"... as Decimals."""
    paid, basis = _d(paid_days), Decimal(basis_days)
    if basis <= 0 or paid < 0 or paid > basis:
        raise ValueError("paid days must be between 0 and the days in the month")
    ratio = paid / basis
    earned = {
        k: rupee(_d(structure[k]) * ratio)
        for k in ("basic", "da", "hra", "other_allowance")
    }
    gross = sum(earned.values(), Decimal(0))
    full_gross = sum(
        (_d(structure[k]) for k in ("basic", "da", "hra", "other_allowance")),
        Decimal(0),
    )

    pf = {
        "wage": Decimal(0),
        "employee": Decimal(0),
        "employer_eps": Decimal(0),
        "employer_epf": Decimal(0),
        "edli": Decimal(0),
        "admin": Decimal(0),
    }
    if structure.get("pf_applicable", True):
        wage = earned["basic"] + earned["da"]
        capped = min(wage, rates["pf.wage_ceiling"])
        pf_wage = wage if structure.get("pf_on_full_wage") else capped
        employer_total = rupee(pf_wage * rates["pf.employer_total_pct"] / HUNDRED)
        eps = rupee(
            capped * rates["pf.eps_pct"] / HUNDRED
        )  # the pension share is always on the capped wage
        pf = {
            "wage": pf_wage,
            "employee": rupee(pf_wage * rates["pf.employee_pct"] / HUNDRED),
            "employer_eps": eps,
            "employer_epf": employer_total - eps,
            "edli": rupee(capped * rates["pf.edli_pct"] / HUNDRED),
            "admin": rupee(pf_wage * rates["pf.admin_pct"] / HUNDRED),
        }

    esi = {
        "wage": Decimal(0),
        "employee": Decimal(0),
        "employer": Decimal(0),
        "applies": False,
    }
    if (
        structure.get("esi_applicable", True)
        and full_gross <= rates["esi.wage_ceiling"]
        and gross > 0
    ):
        esi = {
            "wage": gross,
            "employee": rupee_up(gross * rates["esi.employee_pct"] / HUNDRED),
            "employer": rupee_up(gross * rates["esi.employer_pct"] / HUNDRED),
            "applies": True,
        }

    pt, pt_estimated = (
        pt_detail(pt_slabs, gross, month)
        if structure.get("pt_state")
        else (Decimal(0), False)
    )
    deductions = pf["employee"] + esi["employee"] + pt
    employer_cost = (
        gross
        + pf["employer_eps"]
        + pf["employer_epf"]
        + pf["edli"]
        + pf["admin"]
        + esi["employer"]
    )
    return {
        "paid_days": paid,
        "basis_days": basis_days,
        "earned": earned,
        "gross": gross,
        "pf": pf,
        "esi": esi,
        "professional_tax": pt,
        "pt_estimated": pt_estimated,
        "tds": None,
        "total_deductions": deductions,
        "net_pay": gross - deductions,
        "employer_cost": employer_cost,
    }


# ---------------------------------------------------------------- database side
def _on(rows, day: date):
    return [
        r
        for r in rows
        if r.from_date <= day and (r.to_date is None or r.to_date >= day)
    ]


def rates_on(db: Session, day: date) -> Dict[str, Decimal]:
    """Every rate in force on `day`, keyed "law.code" (the latest from_date wins)."""
    out: Dict[str, Decimal] = {}
    for r in sorted(_on(db.query(StatutoryRate).all(), day), key=lambda r: r.from_date):
        out[f"{r.law}.{r.code}"] = _d(r.value)
    return out


def slabs_on(db: Session, state: Optional[str], day: date) -> List[dict]:
    if not state:
        return []
    rows = _on(db.query(PtSlab).filter(PtSlab.state == state).all(), day)
    return [
        {
            "min_amount": r.min_amount,
            "max_amount": r.max_amount,
            "amount": r.amount,
            "feb_amount": r.feb_amount,
            "period_months": r.period_months,
            "collect_months": r.collect_months,
        }
        for r in sorted(rows, key=lambda r: r.min_amount)
    ]


def structure_on(db: Session, user_id, day: date) -> Optional[SalaryStructure]:
    return (
        db.query(SalaryStructure)
        .filter(
            SalaryStructure.user_id == user_id, SalaryStructure.effective_from <= day
        )
        .order_by(
            SalaryStructure.effective_from.desc(), SalaryStructure.created_at.desc()
        )
        .first()
    )


def days_paid(db: Session, user_id, year: int, month: int) -> Decimal:
    """Days to pay from the attendance book: present 1, half-day 0.5, paid leave 1."""
    first, last = date(year, month, 1), date(
        year, month, calendar.monthrange(year, month)[1]
    )
    total = Decimal(0)
    for status in db.query(Attendance.status).filter(
        Attendance.user_id == user_id, Attendance.date >= first, Attendance.date <= last
    ):
        total += {
            "present": Decimal(1),
            "half-day": Decimal("0.5"),
            "leave": Decimal(1),
        }.get(status[0], Decimal(0))
    return total
