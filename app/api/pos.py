"""Till sessions: open a counter, take cash in and out, see the X-report, close with a count
and get the Z-report. A place manager works only at their own place (see docs/IAM_DESIGN.md).
"""

from datetime import date, datetime, time, timezone
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import Access, require_place
from app.models.till import TillSession
from app.schemas.pos import CashIn, CashOut, CloseTill, OpenTill, SessionOut
from app.services import pos_service

router = APIRouter(prefix="/pos", tags=["POS"])

OPEN = "pos:till:open"
CASH = "pos:till:cash_move"
MANAGE = "pos:till:manage"


def _out(db: Session, s: TillSession) -> SessionOut:
    out = SessionOut.model_validate(s)
    out.movements = [CashOut.model_validate(m) for m in pos_service.movements(db, s)]
    if s.status == "open":
        out.report = pos_service.report(db, s)
    return out


def _see(db: Session, acc: Access, s: TillSession) -> None:
    """Your own till, or any till at a place you manage."""
    if s.opened_by != acc.user.id and not Access(db, acc.user, MANAGE).covers(
        s.plant_unit_id
    ):
        raise HTTPException(status_code=403, detail="That is another cashier's till")


@router.post("/sessions", response_model=SessionOut, status_code=201)
def open_till(
    body: OpenTill,
    acc: Access = Depends(require_place(OPEN)),
    db: Session = Depends(get_db),
):
    """Start a shift at a place that has a till, with the float you counted in."""
    acc.check(body.plant_unit_id)
    s = pos_service.open_till(db, body.plant_unit_id, body.opening_float, acc.user.id)
    return _out(db, s)


@router.get("/sessions/current", response_model=Optional[SessionOut])
def current_till(
    plant_unit_id: UUID,
    acc: Access = Depends(require_place(OPEN)),
    db: Session = Depends(get_db),
):
    """The open till at a place, or null. The counter asks this before it sells."""
    acc.check(plant_unit_id)
    s = pos_service.current(db, plant_unit_id)
    return _out(db, s) if s else None


@router.get("/sessions", response_model=List[SessionOut])
def list_sessions(
    plant_unit_id: Optional[UUID] = None,
    day: Optional[date] = None,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    acc: Access = Depends(require_place(MANAGE)),
    db: Session = Depends(get_db),
):
    """Past and open sessions, newest first, at the places you manage."""
    q = acc.narrow(db.query(TillSession), TillSession.plant_unit_id)
    if plant_unit_id:
        q = q.filter(TillSession.plant_unit_id == plant_unit_id)
    if day:
        lo = datetime.combine(day, time.min, tzinfo=timezone.utc)
        hi = datetime.combine(day, time.max, tzinfo=timezone.utc)
        q = q.filter(TillSession.opened_at >= lo, TillSession.opened_at <= hi)
    rows = q.order_by(TillSession.opened_at.desc()).limit(limit).offset(offset).all()
    return [_out(db, s) for s in rows]


@router.get("/sessions/{session_id}", response_model=SessionOut)
def get_session(
    session_id: UUID,
    acc: Access = Depends(require_place(OPEN)),
    db: Session = Depends(get_db),
):
    """One session with its X-report (open) or frozen Z-report (closed)."""
    s = pos_service.get(db, session_id)
    _see(db, acc, s)
    return _out(db, s)


@router.post("/sessions/{session_id}/cash", response_model=SessionOut)
def cash_movement(
    session_id: UUID,
    body: CashIn,
    acc: Access = Depends(require_place(CASH)),
    db: Session = Depends(get_db),
):
    """Put cash in or take cash out of the drawer outside a sale, with the reason."""
    s = pos_service.get(db, session_id)
    acc.check(s.plant_unit_id)
    pos_service.add_cash(db, s, body.kind, body.amount, body.reason, acc.user.id)
    return _out(db, s)


@router.post("/sessions/{session_id}/close", response_model=SessionOut)
def close_till(
    session_id: UUID,
    body: CloseTill,
    acc: Access = Depends(require_place(OPEN)),
    db: Session = Depends(get_db),
):
    """Close with the cash you counted. Returns the Z-report. A difference needs a note."""
    s = pos_service.get(db, session_id)
    _see(db, acc, s)
    pos_service.close_till(
        db, s, body.counted_cash, body.count_breakdown, body.note, acc.user.id
    )
    return _out(db, s)
