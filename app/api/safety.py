"""The accident register: record an injury, near miss or damage, add what was done after,
close it, and print the register. Lines are never deleted."""

from datetime import date
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import require
from app.models.demolition import DemoBuilding
from app.models.incident import SiteIncident
from app.models.labour import CasualWorker
from app.models.plant_unit import PlantUnit
from app.models.user import User
from app.services import incident_pdf_service
from app.services.letter_service import numbered
from app.services.profit_service import india_today

router = APIRouter(prefix="/safety", tags=["Safety"])
READ, WRITE = "safety:incident:read", "safety:incident:write"

Kind = Literal["injury", "near_miss", "property_damage", "other"]
Severity = Literal["none", "first_aid", "medical", "hospital", "fatal"]


class IncidentIn(BaseModel):
    occurred_on: Optional[date] = None
    occurred_time: Optional[str] = Field(default=None, max_length=10)
    kind: Kind
    severity: Severity = "none"
    place_id: Optional[UUID] = None
    building_id: Optional[UUID] = None
    person_name: Optional[str] = Field(default=None, max_length=120)
    person_role: Optional[str] = Field(default=None, max_length=40)
    user_id: Optional[UUID] = None
    casual_worker_id: Optional[UUID] = None
    what_happened: str = Field(min_length=3, max_length=2000)
    injury: Optional[str] = Field(default=None, max_length=500)
    treatment: Optional[str] = Field(default=None, max_length=500)
    days_lost: int = Field(default=0, ge=0, le=3650)
    reported_to: Optional[str] = Field(default=None, max_length=200)
    corrective_action: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("what_happened")
    @classmethod
    def _filled(cls, v):
        if not v.strip():
            raise ValueError("Say what happened")
        return v.strip()


class IncidentPatch(BaseModel):
    severity: Optional[Severity] = None
    injury: Optional[str] = Field(default=None, max_length=500)
    treatment: Optional[str] = Field(default=None, max_length=500)
    days_lost: Optional[int] = Field(default=None, ge=0, le=3650)
    reported_to: Optional[str] = Field(default=None, max_length=200)
    corrective_action: Optional[str] = Field(default=None, max_length=1000)
    status: Optional[Literal["open", "closed"]] = None


class IncidentOut(IncidentIn):
    id: UUID
    number: str
    occurred_on: date
    status: str
    closed_on: Optional[date] = None
    model_config = ConfigDict(from_attributes=True)


def _find(db: Session, incident_id) -> SiteIncident:
    row = db.get(SiteIncident, incident_id, with_for_update=True)
    if not row:
        raise HTTPException(status_code=404, detail="Entry not found")
    return row


def _exists(db: Session, model, key, what: str):
    if key and not db.get(model, key):
        raise HTTPException(status_code=404, detail=f"{what} not found")


def _name_from_links(db: Session, row: SiteIncident) -> None:
    """Fill the person's name from the linked staff or labourer when none was typed."""
    if row.person_name:
        return
    person = (row.user_id and db.get(User, row.user_id)) or (
        row.casual_worker_id and db.get(CasualWorker, row.casual_worker_id)
    )
    row.person_name = (
        (
            getattr(person, "full_name", None)
            or getattr(person, "username", None)
            or getattr(person, "name", None)
        )
        if person
        else None
    )


@router.post("/incidents", response_model=IncidentOut, status_code=201)
def record(
    data: IncidentIn,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    for model, key, what in (
        (PlantUnit, data.place_id, "Place"),
        (DemoBuilding, data.building_id, "Building"),
        (User, data.user_id, "Staff member"),
        (CasualWorker, data.casual_worker_id, "Worker"),
    ):
        _exists(db, model, key, what)
    when = data.occurred_on or india_today()
    if when > india_today():
        raise HTTPException(status_code=422, detail="That day has not come yet")
    row = SiteIncident(
        number=numbered(db, "ACC", when),
        recorded_by=user.id,
        **data.model_dump(exclude={"occurred_on"}),
        occurred_on=when,
    )
    _name_from_links(db, row)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("/incidents", response_model=List[IncidentOut])
def listing(
    first: Optional[date] = Query(default=None, alias="from"),
    last: Optional[date] = Query(default=None, alias="to"),
    place_id: Optional[UUID] = None,
    status: Optional[Literal["open", "closed"]] = None,
    user: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    return _rows(db, first, last, place_id, status)[:500]


def _rows(db, first, last, place_id=None, status=None):
    q = db.query(SiteIncident)
    if first:
        q = q.filter(SiteIncident.occurred_on >= first)
    if last:
        q = q.filter(SiteIncident.occurred_on <= last)
    if place_id:
        q = q.filter(SiteIncident.place_id == place_id)
    if status:
        q = q.filter(SiteIncident.status == status)
    return q.order_by(SiteIncident.occurred_on.desc(), SiteIncident.number.desc()).all()


@router.patch("/incidents/{incident_id}", response_model=IncidentOut)
def update(
    incident_id: UUID,
    data: IncidentPatch,
    user: User = Depends(require(WRITE)),
    db: Session = Depends(get_db),
):
    row = _find(db, incident_id)
    changes = data.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(row, field, value)
    if "status" in changes:
        row.closed_on = india_today() if row.status == "closed" else None
    db.commit()
    db.refresh(row)
    return row


@router.get("/register.pdf")
def register_pdf(
    first: Optional[date] = Query(default=None, alias="from"),
    last: Optional[date] = Query(default=None, alias="to"),
    user: User = Depends(require(READ)),
    db: Session = Depends(get_db),
):
    """The register for a range of dates; this calendar year if none is given."""
    today = india_today()
    first = first or date(today.year, 1, 1)
    last = last or today
    rows = list(reversed(_rows(db, first, last)))[:300]
    places = {p.id: p.name for p in db.query(PlantUnit)}
    pdf = incident_pdf_service.render(
        db, rows, places, first, last, user.full_name or user.username, today
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="accident-register.pdf"'},
    )
