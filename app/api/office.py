"""The staff notice, and employees' joining details for PF, ESI and tax papers."""

from datetime import date, datetime, timezone
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.db.deps import get_current_user, get_db
from app.iam.service import require
from app.models.office import NoticeAcceptance, StaffDetails
from app.models.user import User
from app.services import audit, staff_notice

notice = APIRouter(prefix="/notice", tags=["Staff notice"])
details = APIRouter(prefix="/statutory", tags=["Statutory pay"])

BOSS = "statutory:structure:write"
# what a full-time employee's papers cannot do without
NEEDED = {
    "date_of_birth": "date of birth",
    "gender": "gender",
    "father_or_spouse": "father's or spouse's name",
    "aadhaar_last4": "Aadhaar (last four digits)",
    "pan": "PAN",
    "bank_account_number": "bank account",
    "ifsc": "IFSC",
    "nominee_name": "nominee",
    "nominee_relation": "nominee's relation",
}


class NoticeOut(BaseModel):
    version: str
    title: str
    text: str
    accepted_at: Optional[datetime] = None


class AcceptIn(BaseModel):
    version: str


def _accepted(db: Session, user: User):
    row = db.get(NoticeAcceptance, (user.id, staff_notice.VERSION))
    return row.accepted_at if row else None


@notice.get("/", response_model=NoticeOut)
def read_notice(me: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The current notice, and when the caller accepted it (empty: not yet)."""
    return NoticeOut(
        version=staff_notice.VERSION,
        title=staff_notice.TITLE,
        text=staff_notice.TEXT,
        accepted_at=_accepted(db, me),
    )


@notice.post("/accept", response_model=NoticeOut)
def accept(
    body: AcceptIn, me: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    if body.version != staff_notice.VERSION:
        raise HTTPException(
            status_code=409, detail="The notice has changed: read it again"
        )
    if not _accepted(db, me):
        db.add(NoticeAcceptance(user_id=me.id, version=body.version))
        db.commit()
    return read_notice(me, db)


class DetailsIn(BaseModel):
    date_of_birth: Optional[date] = None
    gender: Optional[Literal["female", "male", "other"]] = None
    father_or_spouse: Optional[str] = Field(default=None, max_length=80)
    marital_status: Optional[Literal["single", "married", "widowed", "divorced"]] = None
    aadhaar_last4: Optional[str] = Field(default=None, pattern=r"^\d{4}$")
    pan: Optional[str] = Field(default=None, pattern=r"^[A-Z]{5}\d{4}[A-Z]$")
    uan: Optional[str] = Field(default=None, pattern=r"^\d{12}$")
    esi_number: Optional[str] = Field(default=None, pattern=r"^\d{10,17}$")
    bank_account_number: Optional[str] = Field(default=None, pattern=r"^\d{6,20}$")
    ifsc: Optional[str] = Field(default=None, pattern=r"^[A-Z]{4}0[A-Z0-9]{6}$")
    nominee_name: Optional[str] = Field(default=None, max_length=80)
    nominee_relation: Optional[str] = Field(default=None, max_length=40)
    nominee_date_of_birth: Optional[date] = None

    @field_validator("*", mode="before")
    @classmethod
    def blank_is_empty(cls, v):
        if isinstance(v, str):
            v = v.strip()
            return v or None
        return v

    @field_validator("pan", "ifsc", mode="before")
    @classmethod
    def capitals(cls, v):
        return v.strip().upper() or None if isinstance(v, str) else v


class DetailsOut(DetailsIn):
    user_id: UUID
    missing: List[str] = []
    model_config = ConfigDict(from_attributes=True)


class MissingOut(BaseModel):
    user_id: UUID
    name: str
    missing: List[str]


def _missing(row) -> List[str]:
    return [words for key, words in NEEDED.items() if not getattr(row, key, None)]


def _staff(db: Session, user_id: UUID) -> User:
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="Staff member not found")
    return u


def _out(user_id, row) -> DetailsOut:
    values = {k: getattr(row, k, None) for k in DetailsIn.model_fields} if row else {}
    return DetailsOut(user_id=user_id, missing=_missing(row), **values)


@details.get("/details-missing", response_model=List[MissingOut])
def details_missing(_: User = Depends(require(BOSS)), db: Session = Depends(get_db)):
    """Full-time staff (not owners) whose joining details are incomplete."""
    people = db.query(User).filter(
        User.is_active.is_(True), User.role != "owner", User.employment == "full_time"
    )
    rows = {r.user_id: r for r in db.query(StaffDetails)}
    out = [
        MissingOut(
            user_id=u.id,
            name=u.full_name or u.username,
            missing=_missing(rows.get(u.id)),
        )
        for u in people.order_by(User.username)
    ]
    return [m for m in out if m.missing]


@details.get("/details/{user_id}", response_model=DetailsOut)
def get_details(
    user_id: UUID, _: User = Depends(require(BOSS)), db: Session = Depends(get_db)
):
    _staff(db, user_id)
    return _out(user_id, db.get(StaffDetails, user_id))


@details.put("/details/{user_id}", response_model=DetailsOut)
def set_details(
    user_id: UUID,
    body: DetailsIn,
    me: User = Depends(require(BOSS)),
    db: Session = Depends(get_db),
):
    _staff(db, user_id)
    row = db.get(StaffDetails, user_id)
    if row is None:
        row = StaffDetails(user_id=user_id)
        db.add(row)
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    row.updated_by, row.updated_at = me.id, datetime.now(timezone.utc)
    # who changed it, never the numbers themselves
    audit.record(db, me.id, "staff_details", user_id, "update")
    db.commit()
    return _out(user_id, row)
