"""The owner's activity log: who did what, when, from which computer and place."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.security import create_scoped_token, verify_token
from app.db.deps import get_current_user, get_db
from app.iam.service import require
from app.models.activity import ActivityDevice, ActivityLog
from app.models.plant_unit import PlantUnit
from app.models.user import User
from app.services import two_step_service

router = APIRouter(prefix="/activity", tags=["Activity log"])

IST = timezone(timedelta(hours=5, minutes=30))
SHOWN_DAYS = 90  # older lines stay in the table; they are only not listed


def _require_activity_mfa(user: User, x_activity_token: Optional[str]) -> None:
    """When two-step MFA is enabled on the owner/reader account, require a 15-min unlock token."""
    if not user.two_step:
        return
    if not x_activity_token:
        raise HTTPException(
            status_code=403, detail="MFA code required to view Activity"
        )
    try:
        payload = verify_token(x_activity_token)
    except HTTPException:
        raise HTTPException(
            status_code=403, detail="MFA code required to view Activity"
        ) from None
    if payload.get("scope") != "activity" or payload.get("sub") != str(user.id):
        raise HTTPException(
            status_code=403, detail="MFA code required to view Activity"
        )


class LineOut(BaseModel):
    id: UUID
    at: datetime
    user_id: Optional[UUID] = None
    who: Optional[str] = None
    action: str
    method: str
    path: str
    target: Optional[str] = None
    details: Optional[dict] = None
    status: int
    ip: Optional[str] = None
    device_id: Optional[str] = None
    device_name: Optional[str] = None
    place_id: Optional[UUID] = None
    latitude: Optional[Decimal] = None
    longitude: Optional[Decimal] = None
    model_config = ConfigDict(from_attributes=True)


class DeviceOut(BaseModel):
    device_id: str
    name: Optional[str] = None
    place_id: Optional[UUID] = None
    last_seen: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class DeviceIn(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)
    place_id: Optional[UUID] = None


@router.get("/", response_model=List[LineOut])
def lines(
    day: Optional[date] = None,
    user_id: Optional[UUID] = None,
    place_id: Optional[UUID] = None,
    q: Optional[str] = Query(None, max_length=60),
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    x_activity_token: Optional[str] = Header(None),
    user: User = Depends(require("activity:log:read")),
    db: Session = Depends(get_db),
):
    """The last 90 days, newest first. `day` is a day in India (midnight to midnight IST)."""
    _require_activity_mfa(user, x_activity_token)
    since = datetime.now(timezone.utc) - timedelta(days=SHOWN_DAYS)
    query = db.query(ActivityLog).filter(ActivityLog.at >= since)
    if day:
        start = datetime(day.year, day.month, day.day, tzinfo=IST)
        query = query.filter(
            ActivityLog.at >= start, ActivityLog.at < start + timedelta(days=1)
        )
    if user_id:
        query = query.filter(ActivityLog.user_id == user_id)
    if place_id:
        query = query.filter(ActivityLog.place_id == place_id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                ActivityLog.action.ilike(like),
                ActivityLog.who.ilike(like),
                ActivityLog.path.ilike(like),
                ActivityLog.device_name.ilike(like),
            )
        )
    return query.order_by(ActivityLog.at.desc()).offset(offset).limit(limit).all()


class SeenIn(BaseModel):
    event: Literal["screen", "sign_out", "closed"]
    screen: Optional[str] = Field(default=None, max_length=60)


@router.post("/seen", status_code=204)
def seen(
    body: SeenIn,
    request: Request,
    _: User = Depends(get_current_user),
):
    """The app says what someone did that changes nothing on the server: opened a screen,
    signed out, closed the program. The middleware writes the line."""
    words = {"sign_out": "Signed out", "closed": "Closed the program"}
    request.state.activity_action = (
        words.get(body.event) or f"Opened {body.screen or 'a screen'}"
    )


@router.get("/devices", response_model=List[DeviceOut])
def devices(
    _: User = Depends(require("activity:log:read")),
    db: Session = Depends(get_db),
):
    """The computers and phones seen so far."""
    return db.query(ActivityDevice).order_by(ActivityDevice.last_seen.desc()).all()


@router.put("/devices/{device_id}", response_model=DeviceOut)
def set_device(
    device_id: str,
    body: DeviceIn,
    _: User = Depends(require("activity:device:write")),
    db: Session = Depends(get_db),
):
    """Name a computer and say which place it sits at: later lines carry that place."""
    if len(device_id) > 64:
        raise HTTPException(status_code=422, detail="That is not a device id")
    if body.place_id and not db.get(PlantUnit, body.place_id):
        raise HTTPException(status_code=404, detail="Place not found")
    row = db.get(ActivityDevice, device_id)
    if row is None:
        row = ActivityDevice(device_id=device_id)
        db.add(row)
    row.name, row.place_id = body.name or row.name, body.place_id
    db.commit()
    db.refresh(row)
    return row


class UnlockIn(BaseModel):
    code: str = Field(default="", max_length=32)


@router.post("/unlock")
def unlock(
    body: UnlockIn,
    user: User = Depends(require("activity:log:read")),
    db: Session = Depends(get_db),
):
    """Verify the owner's authenticator/recovery code and return a 15-minute Activity token."""
    if user.two_step:
        code = (body.code or "").strip()
        if not code:
            raise HTTPException(status_code=401, detail=two_step_service.CODE_NEEDED)
        if not two_step_service.check(db, user, code):
            raise HTTPException(status_code=401, detail=two_step_service.CODE_WRONG)
    return {
        "token": create_scoped_token(str(user.id), "activity", minutes=15),
        "mfa_required": bool(user.two_step),
        "expires_in_minutes": 15,
    }


class DeleteBatchIn(BaseModel):
    ids: List[UUID] = Field(min_length=1, max_length=500)


@router.post("/delete-batch")
def delete_batch(
    body: DeleteBatchIn,
    x_activity_token: Optional[str] = Header(None),
    user: User = Depends(require("activity:log:read")),
    db: Session = Depends(get_db),
):
    """Owner only: vanish selected activity log records immediately."""
    if user.role != "owner":
        raise HTTPException(
            status_code=403, detail="Only the owner can delete activity records"
        )
    _require_activity_mfa(user, x_activity_token)
    deleted = (
        db.query(ActivityLog)
        .filter(ActivityLog.id.in_(body.ids))
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"deleted": int(deleted or 0)}


@router.delete("/{log_id}", status_code=204)
def delete_line(
    log_id: UUID,
    x_activity_token: Optional[str] = Header(None),
    user: User = Depends(require("activity:log:read")),
    db: Session = Depends(get_db),
):
    """Owner only: vanish one activity log record immediately."""
    if user.role != "owner":
        raise HTTPException(
            status_code=403, detail="Only the owner can delete activity records"
        )
    _require_activity_mfa(user, x_activity_token)
    row = db.get(ActivityLog, log_id)
    if not row:
        raise HTTPException(status_code=404, detail="Activity record not found")
    db.delete(row)
    db.commit()
