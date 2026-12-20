"""Coolies (casual daily labour). Every route is place-aware: a manager of one place sees,
marks and pays only that place's labour."""

from datetime import date
from decimal import Decimal
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import Access, require_place
from app.models.labour import CasualDay, CasualPayment, CasualWorker
from app.models.plant_unit import PlantUnit
from app.services import labour_service as svc
from app.services import muster_pdf_service

router = APIRouter(prefix="/labour", tags=["Casual labour"])

READ, MARK, WRITE, PAY = (
    "labour:casual:read",
    "labour:casual:mark",
    "labour:casual:write",
    "labour:casual:pay",
)
Money = Field(default=Decimal(0), ge=0, max_digits=10, decimal_places=2)


class WorkerIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    phone: Optional[str] = Field(default=None, max_length=20)
    place_id: UUID
    day_rate: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    pay_cycle: Literal["daily", "weekly"] = "daily"
    is_active: bool = True
    notes: Optional[str] = Field(default=None, max_length=200)


class WorkerOut(WorkerIn):
    id: UUID
    model_config = ConfigDict(from_attributes=True)


class DayIn(BaseModel):
    worker_id: UUID
    work_date: date
    place_id: UUID
    portion: Decimal = Field(ge=0, le=2, max_digits=4, decimal_places=2)  # 0 removes
    rate: Optional[Decimal] = Field(default=None, gt=0, max_digits=10, decimal_places=2)
    extra: Decimal = Money
    note: Optional[str] = Field(default=None, max_length=200)
    building_id: Optional[UUID] = None  # the demolition contract


class DayOut(BaseModel):
    id: UUID
    worker_id: UUID
    work_date: date
    place_id: UUID
    portion: Decimal
    rate: Decimal
    extra: Decimal
    amount: Decimal
    note: Optional[str] = None
    building_id: Optional[UUID] = None
    payment_id: Optional[UUID] = None
    model_config = ConfigDict(from_attributes=True)


class SheetRow(BaseModel):
    worker: WorkerOut
    day: Optional[DayOut] = None


class DueOut(BaseModel):
    worker_id: UUID
    name: str
    pay_cycle: str
    place_id: UUID
    days: Decimal
    amount: Decimal
    from_date: date
    upto: date
    due_now: bool


class PayIn(BaseModel):
    worker_id: UUID
    place_id: UUID
    upto: Optional[date] = None
    method: Literal["cash", "upi", "bank"] = "cash"
    expected: Optional[Decimal] = (
        None  # the amount the screen showed: refused if it moved
    )


class VoidIn(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


class PaymentOut(BaseModel):
    id: UUID
    worker_id: UUID
    name: str = ""
    place_id: UUID
    paid_on: date
    from_date: date
    upto: date
    days: Decimal
    amount: Decimal
    method: str
    from_till: bool = False
    voided: bool = False
    void_reason: Optional[str] = None


def _payment_out(db: Session, p: CasualPayment) -> PaymentOut:
    worker = db.get(CasualWorker, p.worker_id)
    return PaymentOut(
        name=worker.name if worker else "",
        from_till=p.till_session_id is not None,
        voided=p.voided_at is not None,
        **{
            k: getattr(p, k)
            for k in (
                "id",
                "worker_id",
                "place_id",
                "paid_on",
                "from_date",
                "upto",
                "days",
                "amount",
                "method",
                "void_reason",
            )
        },
    )


def _place(db: Session, place_id) -> None:
    if not db.get(PlantUnit, place_id):
        raise HTTPException(status_code=404, detail="Place not found")


@router.get("/workers", response_model=List[WorkerOut])
def workers(
    place_id: Optional[UUID] = None,
    all: bool = False,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    q = acc.narrow(db.query(CasualWorker), CasualWorker.place_id)
    if place_id:
        q = q.filter(CasualWorker.place_id == place_id)
    if not all:
        q = q.filter(CasualWorker.is_active.is_(True))
    return q.order_by(CasualWorker.name).all()


@router.post("/workers", response_model=WorkerOut, status_code=201)
def add_worker(
    body: WorkerIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    acc.check(body.place_id)
    _place(db, body.place_id)
    row = CasualWorker(**body.model_dump(), created_by=acc.user.id)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.put("/workers/{worker_id}", response_model=WorkerOut)
def edit_worker(
    worker_id: UUID,
    body: WorkerIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    row = svc.get_worker(db, worker_id, lock=True)
    acc.check(row.place_id)
    acc.check(body.place_id)
    _place(db, body.place_id)
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return row


@router.get("/sheet", response_model=List[SheetRow])
def sheet(
    place_id: UUID,
    work_date: date = Query(alias="date"),
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    """The day's list for a place: its workers, plus anyone else marked there that day."""
    acc.check(place_id)
    days = {
        d.worker_id: d
        for d in db.query(CasualDay).filter_by(place_id=place_id, work_date=work_date)
    }
    rows = (
        db.query(CasualWorker)
        .filter(
            ((CasualWorker.place_id == place_id) & CasualWorker.is_active.is_(True))
            | CasualWorker.id.in_(list(days))
        )
        .order_by(CasualWorker.name)
        .all()
    )
    return [{"worker": w, "day": days.get(w.id)} for w in rows]


@router.put("/days", response_model=Optional[DayOut])
def mark_day(
    body: DayIn,
    acc: Access = Depends(require_place(MARK)),
    db: Session = Depends(get_db),
):
    acc.check(body.place_id)
    _place(db, body.place_id)
    worker = svc.get_worker(db, body.worker_id, lock=True)
    return svc.mark(db, worker, body, acc.user.id)


@router.get("/register.pdf")
def register(
    place_id: UUID,
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    """The muster roll and wage register of one place for a month (YYYY-MM, default this month)."""
    acc.check(place_id)
    place = db.get(PlantUnit, place_id)
    if not place:
        raise HTTPException(status_code=404, detail="Place not found")
    now = svc.today()
    year, mon = (int(month[:4]), int(month[5:])) if month else (now.year, now.month)
    pdf = muster_pdf_service.render(
        db, place, year, mon, acc.user.full_name or acc.user.username, now
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="muster-{year}-{mon:02d}.pdf"'
        },
    )


@router.get("/dues", response_model=List[DueOut])
def dues(
    place_id: Optional[UUID] = None,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    def scope(q):
        q = acc.narrow(q, CasualDay.place_id)
        return q.filter(CasualDay.place_id == place_id) if place_id else q

    return svc.dues(db, scope)


@router.post("/payments", response_model=PaymentOut, status_code=201)
def pay(
    body: PayIn,
    acc: Access = Depends(require_place(PAY)),
    db: Session = Depends(get_db),
):
    acc.check(body.place_id)
    worker = svc.get_worker(db, body.worker_id, lock=True)
    return _payment_out(db, svc.pay(db, worker, body, acc.user.id))


@router.get("/payments", response_model=List[PaymentOut])
def payments(
    place_id: Optional[UUID] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    q = acc.narrow(db.query(CasualPayment), CasualPayment.place_id)
    if place_id:
        q = q.filter(CasualPayment.place_id == place_id)
    return [
        _payment_out(db, p)
        for p in q.order_by(CasualPayment.created_at.desc(), CasualPayment.id)
        .offset(offset)
        .limit(limit)
    ]


@router.post("/payments/{payment_id}/void", response_model=PaymentOut)
def void_payment(
    payment_id: UUID,
    body: VoidIn,
    acc: Access = Depends(require_place(PAY)),
    db: Session = Depends(get_db),
):
    row = db.get(CasualPayment, payment_id)
    if row:
        acc.check(row.place_id)
    return _payment_out(db, svc.void(db, payment_id, body.reason, acc.user.id))
