"""Timber depot: species and grades, lots in the yard, and what happens to them.
Every lot route is place-aware: a depot manager sees and works only their own yard."""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import Access, require_place
from app.models.plant_unit import PlantUnit
from app.models.timber import (
    TimberGrade,
    TimberLot,
    TimberMovement,
    TimberPrice,
    TimberSpecies,
)
from app.models.user import User
from app.schemas.timber import (
    AdjustIn,
    ConvertIn,
    ConvertOut,
    CostIn,
    GradeIn,
    GradeOut,
    IssueIn,
    JobReturnIn,
    LicenceIn,
    LotIn,
    LotOut,
    MeasureOut,
    MoveIn,
    MovementOut,
    OpenJob,
    PriceIn,
    PriceOut,
    SeasoningIn,
    SpeciesIn,
    SpeciesOut,
    SummaryRow,
    TakeIn,
)
from app.services import (
    audit,
    demo_agreement_service,
    letter_service,
    report_pdf,
    timber_jobs,
    timber_pdf,
    timber_register,
)
from app.services import timber_service as svc
from app.services.labour_service import today
from app.services.object_store import S3Store, get_store_or_none
from app.services.profit_service import india_today

router = APIRouter(prefix="/timber", tags=["Timber depot"])

READ, RECEIVE, MOVE, ISSUE, MASTER = (
    "timber:lot:read",
    "timber:lot:receive",
    "timber:lot:move",
    "timber:lot:issue",
    "timber:master:write",
)


def _out(db: Session, lot: TimberLot, with_ledger: bool = False) -> LotOut:
    out = LotOut.model_validate(lot)
    out.m3 = svc.to_m3(lot.cft)
    out.permit_expired = bool(
        lot.permit_expiry
        and lot.permit_expiry < india_today()
        and lot.status == "in_stock"
    )
    if with_ledger:
        rows = (
            db.query(TimberMovement)
            .filter(TimberMovement.lot_id == lot.id)
            .order_by(TimberMovement.created_at)
            .all()
        )
        out.movements = [MovementOut.model_validate(m) for m in rows]
    return out


def _save(db: Session, row):
    try:
        db.add(row)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="That name is already used"
        ) from None
    db.refresh(row)
    return row


# ---------------------------------------------------------------- masters
@router.get("/species", response_model=List[SpeciesOut])
def list_species(
    acc: Access = Depends(require_place(READ)), db: Session = Depends(get_db)
):
    return db.query(TimberSpecies).order_by(TimberSpecies.name).all()


@router.post("/species", response_model=SpeciesOut, status_code=201)
def add_species(
    body: SpeciesIn,
    acc: Access = Depends(require_place(MASTER)),
    db: Session = Depends(get_db),
):
    acc.check(
        None
    )  # masters are the business's, not one yard's: needs the right everywhere
    return _save(db, TimberSpecies(**body.model_dump()))


@router.put("/species/{species_id}", response_model=SpeciesOut)
def edit_species(
    species_id: UUID,
    body: SpeciesIn,
    acc: Access = Depends(require_place(MASTER)),
    db: Session = Depends(get_db),
):
    acc.check(None)
    row = db.get(TimberSpecies, species_id)
    if not row:
        raise HTTPException(status_code=404, detail="Species not found")
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    return _save(db, row)


@router.get("/grades", response_model=List[GradeOut])
def list_grades(
    acc: Access = Depends(require_place(READ)), db: Session = Depends(get_db)
):
    return (
        db.query(TimberGrade).order_by(TimberGrade.sort_order, TimberGrade.name).all()
    )


@router.post("/grades", response_model=GradeOut, status_code=201)
def add_grade(
    body: GradeIn,
    acc: Access = Depends(require_place(MASTER)),
    db: Session = Depends(get_db),
):
    acc.check(None)
    return _save(db, TimberGrade(**body.model_dump()))


@router.put("/grades/{grade_id}", response_model=GradeOut)
def edit_grade(
    grade_id: UUID,
    body: GradeIn,
    acc: Access = Depends(require_place(MASTER)),
    db: Session = Depends(get_db),
):
    acc.check(None)
    row = db.get(TimberGrade, grade_id)
    if not row:
        raise HTTPException(status_code=404, detail="Grade not found")
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    return _save(db, row)


# ---------------------------------------------------------------- price list
def _prices(db: Session) -> List[PriceOut]:
    rows = (
        db.query(TimberPrice, TimberSpecies.name, TimberGrade.name)
        .join(TimberSpecies, TimberSpecies.id == TimberPrice.species_id)
        .outerjoin(TimberGrade, TimberGrade.id == TimberPrice.grade_id)
        .order_by(
            TimberSpecies.name,
            TimberPrice.form,
            TimberGrade.sort_order.nulls_first(),
            TimberGrade.name,
            TimberPrice.unit,
        )
        .all()
    )
    return [_price(p, species, grade) for p, species, grade in rows]


def _price(p: TimberPrice, species: str, grade: Optional[str]) -> PriceOut:
    return PriceOut(
        id=p.id,
        species_id=p.species_id,
        grade_id=p.grade_id,
        form=p.form,
        unit=p.unit,
        rate=p.rate,
        species=species,
        grade=grade,
    )


@router.get("/prices", response_model=List[PriceOut])
def list_prices(
    acc: Access = Depends(require_place(READ)), db: Session = Depends(get_db)
):
    return _prices(db)


@router.put("/prices", response_model=PriceOut)
def set_price(
    body: PriceIn,
    acc: Access = Depends(require_place(MASTER)),
    db: Session = Depends(get_db),
):
    """Add a rate, or change the one for the same species, grade, kind and unit."""
    acc.check(None)
    species = db.get(TimberSpecies, body.species_id)
    grade = db.get(TimberGrade, body.grade_id) if body.grade_id else None
    if not species or (body.grade_id and not grade):
        raise HTTPException(
            status_code=422, detail="That species or grade does not exist"
        )
    row = (
        db.query(TimberPrice)
        .filter_by(
            species_id=body.species_id,
            grade_id=body.grade_id,
            form=body.form,
            unit=body.unit,
        )
        .first()
    ) or TimberPrice(**body.model_dump(exclude={"rate"}))
    row.rate = body.rate
    row.updated_by = acc.user.id
    row.updated_at = datetime.now(timezone.utc)
    row = _save(db, row)
    return _price(row, species.name, grade.name if grade else None)


@router.delete("/prices/{price_id}", status_code=204)
def remove_price(
    price_id: UUID,
    acc: Access = Depends(require_place(MASTER)),
    db: Session = Depends(get_db),
):
    acc.check(None)
    row = db.get(TimberPrice, price_id)
    if not row:
        raise HTTPException(status_code=404, detail="Rate not found")
    db.delete(row)
    db.commit()


@router.get("/prices.pdf")
def prices_pdf(
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """The price list to print or hand to a customer."""
    who, picture = demo_agreement_service.printer(db, acc.user, store)
    pdf = timber_pdf.prices(
        _prices(db), letter_service.get_profile(db), who, picture, today()
    )
    return _pdf(pdf, "timber-price-list.pdf")


# ---------------------------------------------------------------- forest register
def _yard(db: Session, acc: Access, place_id: UUID) -> PlantUnit:
    acc.check(place_id)
    yard = db.get(PlantUnit, place_id)
    if not yard:
        raise HTTPException(status_code=404, detail="Yard not found")
    return yard


@router.get("/yards/{place_id}/licence", response_model=LicenceIn)
def get_licence(
    place_id: UUID,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    return LicenceIn(licence_no=_yard(db, acc, place_id).timber_licence_no)


@router.put("/yards/{place_id}/licence", response_model=LicenceIn)
def set_licence(
    place_id: UUID,
    body: LicenceIn,
    acc: Access = Depends(require_place(MASTER)),
    db: Session = Depends(get_db),
):
    """The yard's timber licence number, printed on its register."""
    _yard(db, acc, place_id).timber_licence_no = body.licence_no
    db.commit()
    return body


@router.get("/register.pdf")
def register_pdf(
    place_id: UUID,
    start_date: date,
    end_date: date,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """One yard's register for a period, to show the forest department."""
    if end_date < start_date:
        raise HTTPException(status_code=422, detail="The period ends before it starts")
    yard = _yard(db, acc, place_id)
    who, picture = demo_agreement_service.printer(db, acc.user, store)
    pdf = timber_register.pdf(
        db,
        yard,
        start_date,
        end_date,
        letter_service.get_profile(db),
        who,
        picture,
        today(),
    )
    return _pdf(pdf, f"timber-register-{start_date}-to-{end_date}.pdf")


# ---------------------------------------------------------------- lots
@router.get("/measure", response_model=MeasureOut)
def measure(
    pieces: int = Query(1, gt=0, le=100000),
    form: str = Query(pattern="^(log|sawn)$"),
    length_ft: Decimal = Query(gt=0, le=100),
    width_in: Optional[Decimal] = Query(None, gt=0),
    thickness_in: Optional[Decimal] = Query(None, gt=0),
    girth_in: Optional[Decimal] = Query(None, gt=0),
    acc: Access = Depends(require_place(READ)),
):
    """What a lot of these measurements comes to, before it is received (for the entry form)."""
    try:
        one = svc.piece_cft(form, length_ft, width_in, thickness_in, girth_in)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    total = svc.q3(one * pieces)
    return MeasureOut(piece_cft=svc.q3(one), lot_cft=total, lot_m3=svc.to_m3(total))


@router.post("/lots", response_model=LotOut, status_code=201)
def receive_lot(
    body: LotIn,
    acc: Access = Depends(require_place(RECEIVE)),
    db: Session = Depends(get_db),
):
    """Book a lot into the yard: its measurements give the cft; the ledger starts with 'receive'."""
    acc.check(body.place_id)
    data = body.model_dump(exclude_none=True)
    data.setdefault("received_on", india_today())
    return _out(db, svc.receive(db, data, acc.user.id), True)


@router.get("/lots", response_model=List[LotOut])
def list_lots(
    place_id: Optional[UUID] = None,
    species_id: Optional[UUID] = None,
    status: Optional[str] = Query(
        "in_stock", pattern="^(in_stock|used_up|written_off|all)$"
    ),
    seasoning: Optional[str] = Query(None, pattern="^(green|air_dried|kiln_dried)$"),
    q: Optional[str] = Query(None, max_length=40),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    """Lots at the yards you may see. Oldest first, so what has waited longest is used first."""
    query = acc.narrow(db.query(TimberLot), TimberLot.place_id)
    if place_id:
        query = query.filter(TimberLot.place_id == place_id)
    if species_id:
        query = query.filter(TimberLot.species_id == species_id)
    if status and status != "all":
        query = query.filter(TimberLot.status == status)
    if seasoning:
        query = query.filter(TimberLot.seasoning == seasoning)
    if q:
        query = query.filter(TimberLot.lot_code.ilike(f"%{q.strip()}%"))
    rows = (
        query.order_by(TimberLot.received_on, TimberLot.lot_code)
        .limit(limit)
        .offset(offset)
        .all()
    )
    return [_out(db, r) for r in rows]


@router.get("/summary", response_model=List[SummaryRow])
def summary(acc: Access = Depends(require_place(READ)), db: Session = Depends(get_db)):
    """What is in the yards now, by species and place."""
    rows = (
        acc.narrow(
            db.query(
                TimberSpecies.id,
                TimberSpecies.name,
                TimberLot.place_id,
                func.count(TimberLot.id),
                func.sum(TimberLot.pieces),
                func.sum(TimberLot.cft),
            )
            .join(TimberSpecies, TimberSpecies.id == TimberLot.species_id)
            .filter(TimberLot.status == "in_stock"),
            TimberLot.place_id,
        )
        .group_by(TimberSpecies.id, TimberSpecies.name, TimberLot.place_id)
        .order_by(TimberSpecies.name)
        .all()
    )
    return [
        SummaryRow(
            species_id=i,
            species=n,
            place_id=p,
            lots=c,
            pieces=int(pc or 0),
            cft=svc.q3(cft or 0),
            m3=svc.to_m3(cft or 0),
        )
        for i, n, p, c, pc, cft in rows
    ]


def _lot(db: Session, acc: Access, lot_id: UUID, lock: bool = False) -> TimberLot:
    lot = svc.get_lot(db, lot_id, lock)
    acc.check(lot.place_id)
    return lot


def _names(db: Session) -> dict:
    """Names for the ids a printout shows (there are few species, grades and places)."""
    users = {u.id: u.full_name or u.username for u in db.query(User).all()}
    return {
        "species": {x.id: x.name for x in db.query(TimberSpecies).all()},
        "grades": {x.id: x.name for x in db.query(TimberGrade).all()},
        "places": {x.id: x.name for x in db.query(PlantUnit).all()},
        "users": users,
    }


def _pdf(content: bytes, name: str) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/lots.pdf")
def lots_pdf(
    place_id: Optional[UUID] = None,
    species_id: Optional[UUID] = None,
    status: Optional[str] = Query(
        "in_stock", pattern="^(in_stock|used_up|written_off|all)$"
    ),
    seasoning: Optional[str] = Query(None, pattern="^(green|air_dried|kiln_dried)$"),
    q: Optional[str] = Query(None, max_length=40),
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """The stock list to print, with the same filters as the lot list and no page limit."""
    query = acc.narrow(db.query(TimberLot), TimberLot.place_id)
    if place_id:
        query = query.filter(TimberLot.place_id == place_id)
    if species_id:
        query = query.filter(TimberLot.species_id == species_id)
    if status and status != "all":
        query = query.filter(TimberLot.status == status)
    if seasoning:
        query = query.filter(TimberLot.seasoning == seasoning)
    if q:
        query = query.filter(TimberLot.lot_code.ilike(f"%{q.strip()}%"))
    lots = (
        query.order_by(TimberLot.received_on, TimberLot.lot_code)
        .limit(report_pdf.MAX_ROWS)
        .all()
    )
    names = _names(db)
    shown = [
        f"status {status.replace('_', ' ')}" if status else "",
        f"species {names['species'].get(species_id)}" if species_id else "",
        f"yard {names['places'].get(place_id)}" if place_id else "",
        f"{seasoning.replace('_', ' ')}" if seasoning else "",
        f'lot code has "{q.strip()}"' if q and q.strip() else "",
    ]
    who, picture = demo_agreement_service.printer(db, acc.user, store)
    pdf = timber_pdf.stock(
        lots,
        names,
        ", ".join(x for x in shown if x),
        letter_service.get_profile(db),
        who,
        picture,
        today(),
    )
    return _pdf(pdf, "timber-stock.pdf")


@router.get("/lots/{lot_id}/ledger.pdf")
def ledger_pdf(
    lot_id: UUID,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """One lot's ledger to print, ending with the signature lines."""
    lot = _lot(db, acc, lot_id)
    moves = (
        db.query(TimberMovement)
        .filter(TimberMovement.lot_id == lot.id)
        .order_by(TimberMovement.created_at)
        .all()
    )
    who, picture = demo_agreement_service.printer(db, acc.user, store)
    pdf = timber_pdf.ledger(
        lot,
        moves,
        _names(db),
        letter_service.get_profile(db),
        who,
        picture,
        today(),
    )
    return _pdf(pdf, f"{lot.lot_code}-ledger.pdf")


@router.get("/lots/{lot_id}", response_model=LotOut)
def get_lot(
    lot_id: UUID,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    return _out(db, _lot(db, acc, lot_id), True)


@router.put("/lots/{lot_id}/cost", response_model=LotOut)
def set_cost(
    lot_id: UUID,
    body: CostIn,
    acc: Access = Depends(require_place(RECEIVE)),
    db: Session = Depends(get_db),
):
    """Enter or correct what a lot cost, also after its wood is used. Job costs and profit
    work from this figure, so they follow it."""
    lot = _lot(db, acc, lot_id, True)
    audit.record(
        db,
        acc.user.id,
        "timber_lots",
        lot.id,
        "UPDATE",
        old={"cost_total": lot.cost_total},
        new={"cost_total": body.cost_total},
    )
    lot.cost_total = body.cost_total
    db.commit()
    db.refresh(lot)
    return _out(db, lot, True)


@router.post("/lots/{lot_id}/move", response_model=LotOut)
def move_lot(
    lot_id: UUID,
    body: MoveIn,
    acc: Access = Depends(require_place(MOVE)),
    db: Session = Depends(get_db),
):
    """Move a lot to another bay or yard. Needs the right at both ends."""
    lot = _lot(db, acc, lot_id, True)
    acc.check(body.place_id)
    return _out(
        db, svc.move(db, lot, body.place_id, body.bay, acc.user.id, body.note), True
    )


@router.post("/lots/{lot_id}/issue", response_model=LotOut)
def issue_pieces(
    lot_id: UUID,
    body: IssueIn,
    acc: Access = Depends(require_place(ISSUE)),
    db: Session = Depends(get_db),
):
    """Send pieces to production, for a job (see /timber/open-jobs) or with a note."""
    lot = _lot(db, acc, lot_id, True)
    lot = timber_jobs.issue(db, lot, body.pieces, acc.user.id, body.job_id, body.note)
    return _out(db, lot, True)


@router.get("/open-jobs", response_model=List[OpenJob])
def open_jobs(
    acc: Access = Depends(require_place(ISSUE)), db: Session = Depends(get_db)
):
    """Production jobs that can still take wood."""
    return timber_jobs.open_jobs(db)


@router.post("/lots/{lot_id}/return-from-job", response_model=LotOut)
def return_from_job(
    lot_id: UUID,
    body: JobReturnIn,
    acc: Access = Depends(require_place(ISSUE)),
    db: Session = Depends(get_db),
):
    """Unused pieces come back from a job into the lot."""
    lot = _lot(db, acc, lot_id, True)
    lot = timber_jobs.give_back(db, lot, body.job_id, body.pieces, acc.user.id)
    return _out(db, lot, True)


@router.post("/lots/{lot_id}/convert", response_model=ConvertOut, status_code=201)
def convert_logs(
    lot_id: UUID,
    body: ConvertIn,
    acc: Access = Depends(require_place(ISSUE)),
    db: Session = Depends(get_db),
):
    """Saw logs into sawn lots; the answer says how much came out and how much was waste."""
    lot = _lot(db, acc, lot_id, True)
    wanted = {o.grade_id for o in body.outputs if o.grade_id}
    if wanted and db.query(TimberGrade).filter(
        TimberGrade.id.in_(wanted)
    ).count() < len(wanted):
        raise HTTPException(status_code=422, detail="That grade does not exist")
    made, taken, sawn = svc.convert(
        db,
        lot,
        body.pieces,
        [o.model_dump() for o in body.outputs],
        acc.user.id,
        india_today(),
        body.note,
    )
    return ConvertOut(
        source=_out(db, lot, True),
        lots=[_out(db, x, True) for x in made],
        taken_cft=taken,
        sawn_cft=sawn,
        waste_cft=taken - sawn,
        yield_percent=svc.q2(sawn * 100 / taken),
    )


@router.post("/lots/{lot_id}/write-off", response_model=LotOut)
def write_off(
    lot_id: UUID,
    body: TakeIn,
    acc: Access = Depends(require_place(ISSUE)),
    db: Session = Depends(get_db),
):
    """Pieces lost, rotted or cut to waste."""
    lot = _lot(db, acc, lot_id, True)
    return _out(
        db, svc.take(db, lot, body.pieces, acc.user.id, "write_off", body.note), True
    )


@router.post("/lots/{lot_id}/adjust", response_model=LotOut)
def count_lot(
    lot_id: UUID,
    body: AdjustIn,
    acc: Access = Depends(require_place(ISSUE)),
    db: Session = Depends(get_db),
):
    """A stock count found a different number of pieces: set it, with the reason."""
    lot = _lot(db, acc, lot_id, True)
    return _out(
        db, svc.adjust(db, lot, body.counted_pieces, acc.user.id, body.note), True
    )


@router.post("/lots/{lot_id}/seasoning", response_model=LotOut)
def seasoning(
    lot_id: UUID,
    body: SeasoningIn,
    acc: Access = Depends(require_place(MOVE)),
    db: Session = Depends(get_db),
):
    lot = _lot(db, acc, lot_id, True)
    return _out(
        db,
        svc.set_seasoning(db, lot, body.state, body.on or india_today(), acc.user.id),
        True,
    )


@router.get("/yield-summary")
def yield_summary(
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    """Timber yield & wastage summary: logs received vs sawn output, issued, and in-stock CFT."""
    return svc.yield_summary(db)
