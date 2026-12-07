from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import Access, require_place
from app.models.machine import Machine
from app.schemas.registers import (
    DowntimeOut,
    DowntimeStart,
    MachineIn,
    MachineOut,
    MachineUpdate,
    MaintenanceIn,
    MaintenanceOut,
)
from app.services import machine_service as service

router = APIRouter(prefix="/machines", tags=["Machines"])


def _at(acc: Access, db: Session, row_id: UUID) -> None:
    """403 unless the caller's right covers where this one is kept (a missing one
    falls through to the 404 the service gives)."""
    row = db.query(Machine.location_id).filter(Machine.id == row_id).first()
    if row:
        acc.check(row[0])


@router.post("/", response_model=MachineOut, status_code=201)
def create_machine(
    body: MachineIn,
    acc: Access = Depends(require_place("machines:machine:write")),
    db: Session = Depends(get_db),
):
    """Add a machine to the register. Owner and manager."""
    acc.check(body.location_id)
    return service.create(db, body)


@router.get("/", response_model=List[MachineOut])
def list_machines(
    location_id: Optional[UUID] = None,
    status: Optional[str] = Query(None, pattern="^(active|down|retired)$"),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    acc: Access = Depends(require_place("machines:machine:read")),
    db: Session = Depends(get_db),
):
    """Machines with what each is worth now and when it is next due for service."""
    return service.list_machines(
        db,
        location_id,
        status,
        limit,
        offset,
        scope=lambda q: acc.narrow(q, Machine.location_id),
    )


@router.get("/due", response_model=List[MachineOut])
def due_for_service(
    within_days: int = Query(14, ge=0, le=365),
    acc: Access = Depends(require_place("machines:machine:read")),
    db: Session = Depends(get_db),
):
    """Machines overdue for service or due within `within_days`, soonest first."""
    return service.due_for_service(
        db, within_days, scope=lambda q: acc.narrow(q, Machine.location_id)
    )


@router.get("/{machine_id}", response_model=MachineOut)
def get_machine(
    machine_id: UUID,
    acc: Access = Depends(require_place("machines:machine:read")),
    db: Session = Depends(get_db),
):
    _at(acc, db, machine_id)
    return service.get(db, machine_id)


@router.put("/{machine_id}", response_model=MachineOut)
def update_machine(
    machine_id: UUID,
    body: MachineUpdate,
    acc: Access = Depends(require_place("machines:machine:write")),
    db: Session = Depends(get_db),
):
    """Change a machine's details, or retire it (status "retired"). Never deleted."""
    _at(acc, db, machine_id)
    acc.check(body.location_id)  # and where it is being moved to
    return service.update(db, machine_id, body)


@router.post(
    "/{machine_id}/maintenance", response_model=MaintenanceOut, status_code=201
)
def add_maintenance(
    machine_id: UUID,
    body: MaintenanceIn,
    acc: Access = Depends(require_place("machines:machine:write")),
    db: Session = Depends(get_db),
):
    """Record a service or repair that has been done, and what it cost."""
    _at(acc, db, machine_id)
    return service.add_maintenance(db, machine_id, body, acc.user.id)


@router.get("/{machine_id}/maintenance", response_model=List[MaintenanceOut])
def list_maintenance(
    machine_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    acc: Access = Depends(require_place("machines:machine:read")),
    db: Session = Depends(get_db),
):
    _at(acc, db, machine_id)
    return service.list_maintenance(db, machine_id, limit, offset)


@router.put("/{machine_id}/maintenance/{entry_id}", response_model=MaintenanceOut)
def edit_maintenance(
    machine_id: UUID,
    entry_id: UUID,
    body: MaintenanceIn,
    acc: Access = Depends(require_place("machines:machine:write")),
    db: Session = Depends(get_db),
):
    """Correct a service or repair entry. The accounts follow at the next posting run."""
    _at(acc, db, machine_id)
    return service.edit_maintenance(db, machine_id, entry_id, body)


@router.post("/{machine_id}/downtime", response_model=DowntimeOut, status_code=201)
def start_downtime(
    machine_id: UUID,
    body: DowntimeStart,
    acc: Access = Depends(require_place("machines:machine:write")),
    db: Session = Depends(get_db),
):
    """The machine stopped working. Marks it down until downtime is ended."""
    _at(acc, db, machine_id)
    return service.start_downtime(db, machine_id, body, acc.user.id)


@router.post("/{machine_id}/downtime/end", response_model=DowntimeOut)
def end_downtime(
    machine_id: UUID,
    acc: Access = Depends(require_place("machines:machine:write")),
    db: Session = Depends(get_db),
):
    """The machine is working again."""
    _at(acc, db, machine_id)
    return service.end_downtime(db, machine_id)


@router.get("/{machine_id}/downtime", response_model=List[DowntimeOut])
def list_downtime(
    machine_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    acc: Access = Depends(require_place("machines:machine:read")),
    db: Session = Depends(get_db),
):
    _at(acc, db, machine_id)
    return service.list_downtime(db, machine_id, limit, offset)
