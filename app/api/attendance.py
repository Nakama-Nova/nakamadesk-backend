import calendar
from datetime import date
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.db.deps import get_current_user, get_uow
from app.iam.service import Access, require, require_place
from app.models.attendance import Attendance
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.attendance import (
    AttendanceCreate,
    AttendanceResponse,
    AttendanceUpdate,
)
from app.schemas.plant_unit import CardScanIn, GeoAttendanceIn, GeoPointIn
from app.services import (
    hr_service,
    muster_pdf_service,
    staff_card_service,
    workforce_service,
)
from app.services.profit_service import india_today

router = APIRouter(prefix="/attendance", tags=["Workforce"])


def _with_holidays(uow, rows, start_date, end_date, user_ids):
    """
    A month sheet needs no second call: when a date range is asked for, public
    holidays are added as rows (status "holiday", no check-in) for the days a person
    has no record of their own. Approved leave is already in `rows` (status "leave").
    Without both dates the answer is exactly what it always was.
    """
    if not (start_date and end_date):
        return rows
    seen = {(r.user_id, r.date) for r in rows}
    extra = hr_service.holiday_rows(uow.session, start_date, end_date, user_ids, seen)
    if not extra:
        return rows
    return sorted(
        [AttendanceResponse.model_validate(r) for r in rows]
        + [AttendanceResponse(**r) for r in extra],
        key=lambda r: (r.date, str(r.user_id)),
    )


@router.post("/", response_model=AttendanceResponse)
def mark_attendance(
    attendance: AttendanceCreate,
    current_user: User = Depends(require("attendance:record:write")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Mark attendance for a specific user.

    RBAC: Restricted to OWNER, MANAGER, and SALES roles.

    Args:
        attendance (AttendanceCreate): Attendance data.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        AttendanceResponse: The created attendance record.
    """
    return workforce_service.mark_attendance(uow, attendance, current_user.id)


@router.post("/mark-present", response_model=AttendanceResponse)
def mark_present_at_location(
    body: GeoAttendanceIn,
    acc: Access = Depends(require_place("attendance:presence:mark")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Mark a person present from the manager's phone, with the phone's GPS position.

    RBAC: OWNER and MANAGER only (SALES keeps the older routes, not this one).

    The server picks the plant unit from the position and the wage from the person's
    own base_daily_wage; the request cannot name either. A position inside no unit is
    recorded as location_status="off_site" for the owner to review, not rejected.
    A position that is out of range or reported with accuracy_m above
    GPS_MAX_ACCURACY_M (100 m by default) is rejected with 422.
    """
    return workforce_service.mark_present_at_location(
        uow, body, acc.user, place_check=acc.check
    )


@router.post("/scan", response_model=AttendanceResponse)
def scan_id_card(
    body: CardScanIn,
    acc: Access = Depends(require_place("attendance:presence:mark")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Mark a person present by scanning the QR on their ID card, from the manager's phone.

    Same rules as /mark-present (the server picks the plant from the GPS fix, the wage
    comes from the person's own record, one record a day, a place manager can only mark
    at a place they cover); the card replaces typing who it is. An unknown, revoked or
    switched-off card is 404, and says nothing about which.
    """
    person = staff_card_service.find(uow.session, body.card)
    if not person:
        raise HTTPException(status_code=404, detail="Card not recognised")
    data = GeoAttendanceIn(user_id=person.id, **body.model_dump(exclude={"card"}))
    return workforce_service.mark_present_at_location(
        uow, data, acc.user, place_check=acc.check
    )


@router.post("/me/check-in", response_model=AttendanceResponse)
def check_in_me(
    body: GeoPointIn,
    current_user: User = Depends(get_current_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Check yourself in from your own phone, with its GPS position.

    Any signed-in person. The server picks the plant unit from the position. Away from
    every unit is recorded as location_status="off_site" (your manager sees it), not
    refused. One record a day; accuracy_m above GPS_MAX_ACCURACY_M gives 422.
    """
    return workforce_service.check_in_self(uow, current_user, body)


@router.post("/me/check-out", response_model=AttendanceResponse)
def check_out_me(
    body: GeoPointIn,
    current_user: User = Depends(get_current_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """End your day: closes today's check-in and works out the hours and wage."""
    return workforce_service.check_out_self(uow, current_user, body)


@router.get("/me/today", response_model=Optional[AttendanceResponse])
def my_day(
    current_user: User = Depends(get_current_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Today's record for me, or null: tells the phone which button to show."""
    return workforce_service.todays_record(uow, current_user.id)


@router.post("/check-in", response_model=AttendanceResponse)
def check_in(
    user_id: UUID,
    current_user: User = Depends(require("attendance:record:write")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Mark a user as checked in.

    RBAC: Restricted to OWNER, MANAGER, and SALES roles.

    Args:
        user_id (UUID): ID of the user to check in.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        AttendanceResponse: The created attendance record.
    """
    return workforce_service.check_in(uow, user_id, current_user.id)


@router.post("/check-out", response_model=AttendanceResponse)
def check_out(
    attendance_id: UUID,
    current_user: User = Depends(require("attendance:record:write")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Mark a user as checked out.

    RBAC: Restricted to OWNER, MANAGER, and SALES roles.

    Args:
        attendance_id (UUID): ID of the attendance record to check out.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        AttendanceResponse: The updated attendance record.
    """
    return workforce_service.check_out(uow, attendance_id, current_user.id)


@router.get("/my", response_model=List[AttendanceResponse])
def get_my_attendance(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve attendance records for the currently authenticated user with pagination.

    Args:
        limit (int): Maximum number of records to return.
        offset (int): Number of records to skip.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        List[AttendanceResponse]: List of attendance records for the user.
    """
    query = uow.attendance.session.query(Attendance).filter(
        Attendance.user_id == current_user.id
    )
    if start_date:
        query = query.filter(Attendance.date >= start_date)
    if end_date:
        query = query.filter(Attendance.date <= end_date)
    rows = query.limit(limit).offset(offset).all()
    return _with_holidays(uow, rows, start_date, end_date, [current_user.id])


@router.get("/all", response_model=List[AttendanceResponse])
def get_all_attendance(
    user_id: Optional[UUID] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    location_status: Optional[str] = Query(None, pattern="^(on_site|off_site)$"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    acc: Access = Depends(require_place("attendance:record:read_all")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve all attendance records with optional filters and pagination.
    location_status=off_site lists the GPS-marked rows outside every plant unit.

    RBAC: Restricted to OWNER, MANAGER, and SALES roles.

    Args:
        user_id (Optional[UUID]): Filter by user ID.
        start_date (Optional[date]): Filter by start date.
        end_date (Optional[date]): Filter by end date.
        location_status (Optional[str]): on_site or off_site.
        limit (int): Maximum records to return.
        offset (int): Records to skip.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        List[AttendanceResponse]: List of attendance records matching the filters.
    """
    query = acc.narrow(
        uow.attendance.session.query(Attendance), Attendance.plant_unit_id
    )
    if user_id:
        query = query.filter(Attendance.user_id == user_id)
    if start_date:
        query = query.filter(Attendance.date >= start_date)
    if end_date:
        query = query.filter(Attendance.date <= end_date)
    if location_status:
        query = query.filter(Attendance.location_status == location_status)
    rows = query.limit(limit).offset(offset).all()
    if acc.limited:  # holiday filler rows belong to no place
        return rows
    return _with_holidays(
        uow, rows, start_date, end_date, [user_id] if user_id else None
    )


@router.get("/register.pdf")
def staff_register(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    acc: Access = Depends(require_place("attendance:record:read_all")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The month's muster roll of staff (YYYY-MM, default this month). A place manager gets
    only the days marked at their places."""
    now = india_today()
    year, mon = (int(month[:4]), int(month[5:])) if month else (now.year, now.month)
    first = date(year, mon, 1)
    last = date(year, mon, calendar.monthrange(year, mon)[1])
    q = (
        uow.session.query(Attendance)
        .filter(Attendance.date >= first, Attendance.date <= last)
        .order_by(Attendance.date)
    )
    rows = acc.narrow(q, Attendance.plant_unit_id).all()
    pdf = muster_pdf_service.render_staff(
        uow.session, rows, year, mon, acc.user.full_name or acc.user.username, now
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="staff-muster-{year}-{mon:02d}.pdf"'
        },
    )


@router.patch("/{attendance_id}", response_model=AttendanceResponse)
def update_attendance_record(
    attendance_id: UUID,
    update_data: AttendanceUpdate,
    acc: Access = Depends(require_place("attendance:record:edit")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Update an existing attendance record.

    RBAC: Restricted to OWNER and MANAGER roles.

    Args:
        attendance_id (UUID): ID of the attendance record to update.
        update_data (AttendanceUpdate): Updated data.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        AttendanceResponse: The updated attendance record.

    Raises:
        HTTPException: If attendance record is not found.
    """
    row = (
        uow.session.query(Attendance.plant_unit_id)
        .filter(Attendance.id == attendance_id)
        .first()
    )
    if row:  # a missing record falls through to the 404 below
        acc.check(row[0])
    db_attendance = workforce_service.update_attendance(uow, attendance_id, update_data)
    if not db_attendance:
        raise HTTPException(status_code=404, detail="Attendance record not found")
    return db_attendance
