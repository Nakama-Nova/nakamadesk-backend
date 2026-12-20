"""Statutory pay: each person's salary structure and a month's PF, ESI and professional tax.
Salary is paymaster territory (owner, manager); nothing here moves money, it only works out
what the law says the month's pay is."""

import calendar
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import require
from app.models.statutory import PtSlab, SalaryStructure
from app.models.user import User
from app.services import statutory_files
from app.services import statutory_service as svc
from app.services.profit_service import india_today

router = APIRouter(prefix="/statutory", tags=["Statutory pay"])


class StructureIn(BaseModel):
    effective_from: Optional[date] = None  # leave out: today
    basic: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    da: Decimal = Field(default=Decimal(0), ge=0, max_digits=12, decimal_places=2)
    hra: Decimal = Field(default=Decimal(0), ge=0, max_digits=12, decimal_places=2)
    other_allowance: Decimal = Field(
        default=Decimal(0), ge=0, max_digits=12, decimal_places=2
    )
    pf_applicable: bool = True
    pf_on_full_wage: bool = False
    esi_applicable: bool = True
    pt_state: Optional[str] = Field(default=None, max_length=40)


class StructureOut(StructureIn):
    id: UUID
    user_id: UUID
    effective_from: date
    model_config = ConfigDict(from_attributes=True)


class PfOut(BaseModel):
    wage: Decimal
    employee: Decimal
    employer_eps: Decimal
    employer_epf: Decimal
    edli: Decimal
    admin: Decimal


class EsiOut(BaseModel):
    applies: bool
    wage: Decimal
    employee: Decimal
    employer: Decimal


class PreviewOut(BaseModel):
    user_id: UUID
    month: str
    paid_days: Decimal
    basis_days: int
    earned: Dict[str, Decimal]
    gross: Decimal
    pf: PfOut
    esi: EsiOut
    professional_tax: Decimal
    pt_estimated: bool = (
        False  # a half-yearly tax matched on this month's pay x the months
    )
    tds: Optional[Decimal] = None  # income tax is not worked out yet
    total_deductions: Decimal
    net_pay: Decimal
    employer_cost: Decimal


class RateOut(BaseModel):
    key: str
    value: Decimal


def _check(problem: Optional[str]) -> None:
    if problem:
        raise HTTPException(status_code=422, detail=problem)


def _user(db: Session, user_id: UUID) -> User:
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="Staff member not found")
    return u


@router.get("/rates", response_model=List[RateOut])
def rates(
    _: User = Depends(require("statutory:payroll:read")),
    db: Session = Depends(get_db),
):
    """The statutory rates in force today (PF, ESI): what the month's figures are built from."""
    return [
        RateOut(key=k, value=v)
        for k, v in sorted(svc.rates_on(db, india_today()).items())
    ]


class PtStateOut(BaseModel):
    state: str
    half_yearly: bool


@router.get("/pt-states", response_model=List[PtStateOut])
def pt_states(
    _: User = Depends(require("statutory:payroll:read")),
    db: Session = Depends(get_db),
):
    """The states with professional tax slabs on the server: the ones a salary structure can name."""
    rows: dict = {}
    for s in db.query(PtSlab).filter(PtSlab.to_date.is_(None)):
        rows[s.state] = rows.get(s.state, False) or (s.period_months or 1) > 1
    return [PtStateOut(state=k, half_yearly=v) for k, v in sorted(rows.items())]


class RatesIn(BaseModel):
    from_date: date  # the 1st of the first month the new figures apply to
    rates: Dict[str, Decimal] = Field(min_length=1)


class SlabIn(BaseModel):
    min_amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    max_amount: Optional[Decimal] = Field(default=None, max_digits=12, decimal_places=2)
    amount: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    feb_amount: Optional[Decimal] = Field(
        default=None, ge=0, max_digits=10, decimal_places=2
    )
    model_config = ConfigDict(from_attributes=True)


class SlabsIn(BaseModel):
    state: str = Field(min_length=2, max_length=40)
    from_date: date
    period_months: int = 1
    collect_months: List[int] = []
    slabs: List[SlabIn] = Field(min_length=1, max_length=30)


class SlabsOut(BaseModel):
    state: str
    from_date: Optional[date] = None
    period_months: int = 1
    collect_months: List[int] = []
    slabs: List[SlabIn] = []


@router.put("/rates", response_model=List[RateOut])
def set_rates(
    body: RatesIn,
    me: User = Depends(require("statutory:rates:write")),
    db: Session = Depends(get_db),
):
    """New PF / ESI figures from the 1st of a month; earlier months keep the old ones."""
    _check(svc.rates_problem(body.from_date, body.rates))
    svc.set_rates(db, body.from_date, body.rates, me.id)
    return [
        RateOut(key=k, value=v)
        for k, v in sorted(svc.rates_on(db, body.from_date).items())
    ]


def _slabs_out(db: Session, state: str) -> SlabsOut:
    rows = svc.latest_slabs(db, state)
    if not rows:
        return SlabsOut(state=state)
    first = rows[0]
    return SlabsOut(
        state=state,
        from_date=first.from_date,
        period_months=first.period_months or 1,
        collect_months=[int(m) for m in (first.collect_months or "").split(",") if m],
        slabs=[SlabIn.model_validate(r) for r in rows],
    )


@router.get("/pt-slabs", response_model=SlabsOut)
def pt_slabs(
    state: str = Query(min_length=2, max_length=40),
    _: User = Depends(require("statutory:payroll:read")),
    db: Session = Depends(get_db),
):
    """The newest slab table saved for a state (empty when there is none)."""
    return _slabs_out(db, state)


@router.put("/pt-slabs", response_model=SlabsOut)
def set_pt_slabs(
    body: SlabsIn,
    me: User = Depends(require("statutory:rates:write")),
    db: Session = Depends(get_db),
):
    """Replace a state's professional tax table from the 1st of a month."""
    slabs = sorted((s.model_dump() for s in body.slabs), key=lambda s: s["min_amount"])
    _check(
        svc.slabs_problem(
            body.from_date, body.period_months, body.collect_months, slabs
        )
    )
    state = body.state.strip()
    svc.set_slabs(
        db, state, body.from_date, body.period_months, body.collect_months, slabs, me.id
    )
    return _slabs_out(db, state)


@router.get("/structure/{user_id}", response_model=List[StructureOut])
def structure_history(
    user_id: UUID,
    _: User = Depends(require("statutory:payroll:read")),
    db: Session = Depends(get_db),
):
    """Every salary structure this person has had, newest first."""
    _user(db, user_id)
    return (
        db.query(SalaryStructure)
        .filter(SalaryStructure.user_id == user_id)
        .order_by(
            SalaryStructure.effective_from.desc(), SalaryStructure.created_at.desc()
        )
        .all()
    )


@router.put("/structure/{user_id}", response_model=StructureOut)
def set_structure(
    user_id: UUID,
    body: StructureIn,
    me: User = Depends(require("statutory:structure:write")),
    db: Session = Depends(get_db),
):
    """Give someone a salary structure from a date. It applies to that month on; earlier
    months keep the one they had (a new row, never an edit)."""
    _user(db, user_id)
    row = SalaryStructure(
        user_id=user_id,
        created_by=me.id,
        **body.model_dump(exclude={"effective_from"}),
        effective_from=body.effective_from or india_today(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("/preview", response_model=PreviewOut)
def preview(
    user_id: UUID,
    month: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    paid_days: Optional[Decimal] = Query(None, ge=0),
    _: User = Depends(require("statutory:payroll:read")),
    db: Session = Depends(get_db),
):
    """A month's pay with PF, ESI and professional tax. Days paid come from the attendance
    book unless you give them; the month's calendar days are the basis."""
    _user(db, user_id)
    year, mon = int(month[:4]), int(month[5:])
    first = date(year, mon, 1)
    basis = calendar.monthrange(year, mon)[1]
    st = svc.structure_on(
        db, user_id, date(year, mon, basis)
    )  # the one in force by month end
    if not st:
        raise HTTPException(
            status_code=404,
            detail="This person has no salary structure yet. Set one first.",
        )
    paid = paid_days if paid_days is not None else svc.days_paid(db, user_id, year, mon)
    try:
        out = svc.compute(
            {c.name: getattr(st, c.name) for c in SalaryStructure.__table__.columns},
            paid,
            basis,
            mon,
            svc.rates_on(db, first),
            svc.slabs_on(db, st.pt_state, first),
            svc.esi_carried(db, user_id, year, mon),
        )
    except (ValueError, KeyError) as e:
        raise HTTPException(
            status_code=422,
            detail=(
                str(e)
                if isinstance(e, ValueError)
                else f"No statutory rate set for {e}"
            ),
        ) from None
    return PreviewOut(user_id=user_id, month=month, **out)


MONTH = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class MonthFilesOut(BaseModel):
    month: str
    esi_people: int
    esi_wages: Decimal
    esi_employee: Decimal
    esi_employer: Decimal
    pf_people: int
    pf_employee: Decimal
    pf_employer: Decimal
    missing_esi_number: List[str]
    missing_uan: List[str]
    no_days_marked: List[str]


def _built(make, db: Session, month: str):
    try:
        return make(db, int(month[:4]), int(month[5:]))
    except KeyError as e:
        raise HTTPException(422, f"No statutory rate set for {e}") from None


@router.get("/files", response_model=MonthFilesOut)
def month_files(
    month: str = MONTH,
    _: User = Depends(require("statutory:payroll:read")),
    db: Session = Depends(get_db),
):
    """What the month's ESI and PF files will hold, and who is missing a number."""
    return _built(statutory_files.summary, db, month)


def _download(body: str, name: str, kind: str) -> Response:
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    return Response(body, media_type=kind, headers=headers)


@router.get("/files/esi")
def esi_file(
    month: str = MONTH,
    _: User = Depends(require("statutory:payroll:read")),
    db: Session = Depends(get_db),
):
    """The ESIC monthly contribution sheet (CSV; paste into the portal's template)."""
    body = _built(statutory_files.esi_csv, db, month)
    return _download(body, f"ESI-{month}.csv", "text/csv; charset=utf-8")


@router.get("/files/pf")
def pf_file(
    month: str = MONTH,
    _: User = Depends(require("statutory:payroll:read")),
    db: Session = Depends(get_db),
):
    """The EPFO ECR text file for the month."""
    body = _built(statutory_files.ecr_text, db, month)
    return _download(body, f"PF-ECR-{month}.txt", "text/plain; charset=utf-8")
