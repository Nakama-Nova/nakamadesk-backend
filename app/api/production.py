"""
REST API routes for Production Job management.

Exposes endpoints for creating manufacturing jobs, listing/retrieving
them, and managing worker assignments. Follows the same project
conventions as orders.py, raw_materials.py et al.

RBAC design:
  - OWNER + MANAGER: full access
  - ACHARI: can view jobs assigned to them; may not create
  - WORKER: read-only on their assigned jobs (future scope)
"""

from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.db.deps import get_uow
from app.iam.service import allowed, require
from app.models.design import Design
from app.models.machine import Machine, ProductionMachineLog
from app.models.production_job import ProductionJob
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.cancel import CancelRequest
from app.schemas.production import (
    JobDesignOut,
    ProductionJobCreate,
    ProductionJobResponse,
    WorkerAssignmentCreate,
    WorkerAssignmentResponse,
)
from app.schemas.timber import JobTimberOut
from app.services import design_service, job_designs, production_service, timber_jobs
from app.services.object_store import S3Store, get_store_or_none

router = APIRouter(prefix="/production", tags=["Production"])


class CompleteJobRequest(BaseModel):
    """Request body for completing a production job."""

    produced_quantity: int = Field(..., ge=1, description="Number of units produced")


@router.post("/jobs", response_model=ProductionJobResponse, status_code=201)
def create_production_job(
    job_data: ProductionJobCreate,
    current_user: User = Depends(require("production:job:create")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Create a new manufacturing/production job.

    A job can be linked to a customer order (order_id) for made-to-order
    work, or standalone (order_id=None) for building stock speculatively.

    Either item_id (catalogue product) or custom_desc (bespoke piece)
    must be provided.

    RBAC: OWNER, MANAGER.

    Args:
        job_data (ProductionJobCreate): Validated production job payload.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work for database operations.

    Returns:
        ProductionJobResponse: The created job with worker assignments.
    """
    return production_service.create_job(uow, job_data, created_by=current_user.id)


@router.get("/jobs", response_model=List[ProductionJobResponse])
def list_production_jobs(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: Optional[str] = Query(
        None,
        description="Filter by status: pending|in_progress|completed|cancelled",
    ),
    order_id: Optional[UUID] = None,
    assigned_to: Optional[UUID] = None,
    current_user: User = Depends(require("production:job:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    List production jobs with optional filtering and pagination.

    RBAC: OWNER, MANAGER, ACHARI.

    Args:
        limit (int): Maximum records to return.
        offset (int): Records to skip.
        status (Optional[str]): Filter by job status.
        order_id (Optional[UUID]): Filter by linked order.
        assigned_to (Optional[UUID]): Filter by supervisor.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work.

    Returns:
        List[ProductionJobResponse]: Matching jobs with assignments.
    """
    return production_service.list_jobs(
        uow,
        limit=limit,
        offset=offset,
        status=status,
        order_id=order_id,
        assigned_to=assigned_to,
    )


@router.get("/jobs/{job_id}", response_model=ProductionJobResponse)
def get_production_job(
    job_id: UUID,
    current_user: User = Depends(require("production:job:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Retrieve a specific production job by its unique ID.

    RBAC: OWNER, MANAGER, ACHARI.

    Args:
        job_id (UUID): Unique identifier of the production job.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work.

    Returns:
        ProductionJobResponse: Job details with worker assignments.

    Raises:
        HTTPException 404: If the job does not exist.
    """
    job = production_service.get_job(uow, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Production job not found")
    return job


@router.get("/jobs/{job_id}/timber", response_model=JobTimberOut)
def get_job_timber(
    job_id: UUID,
    current_user: User = Depends(require("production:job:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The yard timber in a job. Its cost is shown to those who may see the timber yard."""
    if not production_service.get_job(uow, job_id):
        raise HTTPException(status_code=404, detail="Production job not found")
    may_cost = allowed(uow.session, current_user, "timber:lot:read")
    return timber_jobs.used(uow.session, job_id, may_cost)


def _job_designs(uow: AbstractUnitOfWork, job_id: UUID) -> List[dict]:
    job = production_service.get_job(uow, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Production job not found")
    return job_designs.of_item(uow.session, job.item_id)


@router.get("/jobs/{job_id}/designs", response_model=List[JobDesignOut])
def get_job_designs(
    job_id: UUID,
    current_user: User = Depends(require("production:job:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The designs of the product this job makes, and where each is carved on it."""
    return _job_designs(uow, job_id)


@router.get("/jobs/{job_id}/designs/{design_id}/image")
def get_job_design_image(
    job_id: UUID,
    design_id: UUID,
    current_user: User = Depends(require("production:job:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
    store: Optional[S3Store] = Depends(get_store_or_none),
) -> Response:
    """
    The picture of one of this job's designs. The rest of the design library stays
    owner and artisan only.
    """
    mine = any(d["id"] == design_id for d in _job_designs(uow, job_id))
    design = uow.session.get(Design, design_id) if mine else None
    return design_service.image_response(design, store)


@router.post(
    "/jobs/{job_id}/assign-worker",
    response_model=WorkerAssignmentResponse,
    status_code=201,
)
def assign_worker_to_job(
    job_id: UUID,
    assignment_data: WorkerAssignmentCreate,
    current_user: User = Depends(require("production:job:assign")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Assign a worker to a production job with an optional craft role.

    Idempotent: re-assigning a previously removed worker reactivates
    their record rather than creating a duplicate.

    RBAC: OWNER, MANAGER.

    Args:
        job_id (UUID): Unique identifier of the production job.
        assignment_data (WorkerAssignmentCreate): Worker ID and craft role.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work.

    Returns:
        WorkerAssignmentResponse: The created or reactivated assignment.

    Raises:
        HTTPException 404: If job or worker not found.
        HTTPException 400: If worker is already actively assigned.
    """
    return production_service.assign_worker(uow, job_id, assignment_data)


@router.delete(
    "/jobs/{job_id}/workers/{worker_id}",
    response_model=WorkerAssignmentResponse,
)
def remove_worker_from_job(
    job_id: UUID,
    worker_id: UUID,
    current_user: User = Depends(require("production:job:assign")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Soft-remove a worker from a production job.

    Sets removed_at on the assignment record; does not delete it.
    This preserves history for wage calculations.

    RBAC: OWNER, MANAGER.

    Args:
        job_id (UUID): Unique identifier of the production job.
        worker_id (UUID): Unique identifier of the worker to remove.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work.

    Returns:
        WorkerAssignmentResponse: The soft-removed assignment record.

    Raises:
        HTTPException 404: If no active assignment is found.
    """
    return production_service.remove_worker(uow, job_id, worker_id)


# ---------------------------------------------------------------------------
# Day 2: Job lifecycle transitions
# ---------------------------------------------------------------------------


@router.patch("/jobs/{job_id}/start", response_model=ProductionJobResponse)
def start_production_job(
    job_id: UUID,
    current_user: User = Depends(require("production:job:run")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Start a production job.

    Fetches the BOM for the job's item, consumes raw material stock for
    each BOM entry (including wastage), creates material allocation records,
    and transitions the job status from 'pending' → 'in_progress'.

    Fails atomically if any material has insufficient stock.

    RBAC: OWNER, MANAGER.

    Args:
        job_id (UUID): Unique identifier of the production job.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work.

    Returns:
        ProductionJobResponse: Job with updated status and started_at.

    Raises:
        HTTPException 404: If job not found.
        HTTPException 400: If job is not 'pending' or stock is insufficient.
    """
    return production_service.start_job(uow, job_id, started_by=current_user.id)


@router.patch("/jobs/{job_id}/complete", response_model=ProductionJobResponse)
def complete_production_job(
    job_id: UUID,
    body: CompleteJobRequest,
    current_user: User = Depends(require("production:job:run")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Complete a production job and add finished goods to stock.

    Transitions job from 'in_progress' → 'completed' and increments
    the catalogue item's current_stock by produced_quantity.

    RBAC: OWNER, MANAGER.

    Args:
        job_id (UUID): Unique identifier of the production job.
        body (CompleteJobRequest): Contains produced_quantity.
        current_user (User): Authenticated user.
        uow (AbstractUnitOfWork): Unit of Work.

    Returns:
        ProductionJobResponse: Job with updated status and completed_at.

    Raises:
        HTTPException 404: If job not found.
        HTTPException 400: If job is not 'in_progress'.
    """
    return production_service.complete_job(
        uow,
        job_id,
        produced_quantity=body.produced_quantity,
        completed_by=current_user.id,
    )


@router.post("/jobs/{job_id}/cancel", response_model=ProductionJobResponse)
def cancel_production_job(
    job_id: UUID,
    body: CancelRequest,
    current_user: User = Depends(require("production:job:cancel")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Cancel a job that is not finished. Material it had taken goes back into stock."""
    return production_service.cancel_job(uow, job_id, body.reason, current_user.id)


class MachineLogCreate(BaseModel):
    machine_id: UUID
    hours: Decimal = Field(..., gt=0, max_digits=8, decimal_places=2)
    bit_or_tool: Optional[str] = Field(default=None, max_length=120)
    bit_wear_cost: Decimal = Field(
        default=Decimal("0.00"), ge=0, max_digits=10, decimal_places=2
    )
    notes: Optional[str] = Field(default=None, max_length=500)


class MachineLogOut(BaseModel):
    id: UUID
    job_id: UUID
    machine_id: UUID
    machine_name: Optional[str] = None
    hours: Decimal
    bit_or_tool: Optional[str] = None
    bit_wear_cost: Decimal
    notes: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


@router.post(
    "/jobs/{job_id}/machine-logs",
    response_model=MachineLogOut,
    status_code=201,
)
def log_job_machine_time(
    job_id: UUID,
    body: MachineLogCreate,
    current_user: User = Depends(require("production:job:run")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Log CNC / router machine hours and bit/tool wear on a production job."""
    with uow:
        job = uow.session.get(ProductionJob, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Production job not found")
        machine = uow.session.get(Machine, body.machine_id)
        if not machine:
            raise HTTPException(status_code=404, detail="Machine not found")
        row = ProductionMachineLog(
            job_id=job_id,
            machine_id=body.machine_id,
            hours=body.hours,
            bit_or_tool=body.bit_or_tool,
            bit_wear_cost=body.bit_wear_cost,
            notes=body.notes,
            logged_by=current_user.id,
        )
        uow.session.add(row)
        uow.commit()
        uow.session.refresh(row)
        return MachineLogOut(
            id=row.id,
            job_id=row.job_id,
            machine_id=row.machine_id,
            machine_name=machine.name,
            hours=row.hours,
            bit_or_tool=row.bit_or_tool,
            bit_wear_cost=row.bit_wear_cost,
            notes=row.notes,
        )


@router.get("/jobs/{job_id}/machine-logs", response_model=List[MachineLogOut])
def list_job_machine_logs(
    job_id: UUID,
    current_user: User = Depends(require("production:job:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """List machine / CNC hours and bit wear logged on a production job."""
    rows = (
        uow.session.query(ProductionMachineLog, Machine.name)
        .join(Machine, Machine.id == ProductionMachineLog.machine_id)
        .filter(ProductionMachineLog.job_id == job_id)
        .order_by(ProductionMachineLog.created_at.desc())
        .all()
    )
    return [
        MachineLogOut(
            id=log.id,
            job_id=log.job_id,
            machine_id=log.machine_id,
            machine_name=mname,
            hours=log.hours,
            bit_or_tool=log.bit_or_tool,
            bit_wear_cost=log.bit_wear_cost,
            notes=log.notes,
        )
        for log, mname in rows
    ]
