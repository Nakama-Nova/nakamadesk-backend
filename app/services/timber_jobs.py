"""Yard timber and production jobs: wood issued to a job, given back, and what it cost.

The ledger holds it all: an 'issue' with a job_id takes wood for that job, a 'job_return'
brings some back."""

from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.production_job import ProductionJob
from app.models.timber import TimberLot, TimberMovement, TimberSpecies
from app.services import timber_service as timber

OPEN = ("pending", "in_progress")


def open_jobs(db: Session) -> list:
    rows = (
        db.query(ProductionJob)
        .filter(ProductionJob.status.in_(OPEN))
        .order_by(ProductionJob.job_number.desc())
        .limit(200)
        .all()
    )
    return [
        {
            "id": j.id,
            "job_number": j.job_number,
            "what": j.custom_desc or (j.item.name if j.item else ""),
        }
        for j in rows
    ]


def issue(db: Session, lot: TimberLot, pieces: int, user_id, job_id=None, note=None):
    """Send pieces to production, for a job when one is chosen."""
    if job_id:
        job = db.get(ProductionJob, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Production job not found")
        if job.status not in OPEN:
            raise HTTPException(
                status_code=400, detail=f"Job {job.job_number} is {job.status}"
            )
        note = f"job {job.job_number}" + (f": {note}" if note else "")
    return timber.take(db, lot, pieces, user_id, "issue", note, job_id=job_id)


def _held(db: Session, job_id: UUID) -> dict:
    """{lot_id: (pieces, cft)} this job has out of each lot, net of what came back."""
    rows = (
        db.query(
            TimberMovement.lot_id,
            func.sum(TimberMovement.pieces_delta),
            func.sum(TimberMovement.cft_delta),
        )
        .filter(TimberMovement.job_id == job_id)
        .group_by(TimberMovement.lot_id)
    )
    return {lot: (-int(p), -Decimal(c)) for lot, p, c in rows if p}


def give_back(db: Session, lot: TimberLot, job_id: UUID, pieces: int, user_id):
    """Unused pieces go from a job back into their lot (the lot is locked by the caller)."""
    job = db.get(ProductionJob, job_id)
    out, cft = _held(db, job_id).get(lot.id, (0, Decimal(0)))
    if not job or pieces > out:
        raise HTTPException(
            status_code=422,
            detail=f"That job has {out} piece(s) of {lot.lot_code}",
        )
    share = cft if pieces == out else timber.q3(cft * pieces / out)
    lot.pieces += pieces
    lot.cft = Decimal(lot.cft) + share
    lot.status = "in_stock"
    timber.record(
        db,
        lot,
        "job_return",
        user_id,
        pieces,
        share,
        to=lot.place_id,
        note=f"back from job {job.job_number}",
        job_id=job_id,
    )
    db.commit()
    db.refresh(lot)
    return lot


def used(db: Session, job_id: UUID, with_cost: bool) -> dict:
    """The wood in a job, lot by lot. Cost is the lot's own cost for that volume."""
    held = _held(db, job_id)
    rows = (
        db.query(TimberLot, TimberSpecies.name)
        .join(TimberSpecies, TimberSpecies.id == TimberLot.species_id)
        .filter(TimberLot.id.in_(held))
        .order_by(TimberLot.lot_code)
    )
    lots, missing, total = [], 0, Decimal(0)
    for lot, species in rows:
        pieces, cft = held[lot.id]
        cost = None
        if lot.cost_total is None or not lot.received_cft:
            missing += 1
        else:
            cost = timber.q2(Decimal(lot.cost_total) * cft / Decimal(lot.received_cft))
            total += cost
        lots.append(
            {
                "lot_id": lot.id,
                "lot_code": lot.lot_code,
                "species": species,
                "form": lot.form,
                "pieces": pieces,
                "cft": cft,
                "cost": cost if with_cost else None,
            }
        )
    return {
        "lots": lots,
        "cft": sum((x["cft"] for x in lots), Decimal(0)),
        "cost": total if with_cost else None,
        "without_cost": missing if with_cost else 0,
    }
