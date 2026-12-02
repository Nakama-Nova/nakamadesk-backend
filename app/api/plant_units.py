from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError

from app.db.deps import get_current_user, get_uow
from app.iam.service import require
from app.models.plant_unit import PlantUnit
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.plant_unit import PlantUnitIn, PlantUnitOut
from app.services import geo_polygon, plant_unit_service

router = APIRouter(prefix="/plant-units", tags=["Plant units"])


@router.get("/", response_model=List[PlantUnitOut])
def list_plant_units(
    _: User = Depends(get_current_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Every plant unit, for any signed-in user (the phone app needs the list)."""
    return uow.session.query(PlantUnit).order_by(PlantUnit.code).all()


def _centre_on_boundary(values: dict) -> dict:
    """With an outline, the centre and radius follow it, so the list and the circle
    fallback can never disagree with the map."""
    ring = geo_polygon.ring_of(values.get("boundary"))
    if ring:
        values["latitude"], values["longitude"] = geo_polygon.centre(ring)
        values["radius_m"] = max(1.0, round(geo_polygon.radius_m(ring), 1))
    return values


def _no_overlap(uow: AbstractUnitOfWork, boundary, own_id=None) -> None:
    """409 if this outline shares ground with another active unit's outline."""
    if not boundary:
        return
    ring = geo_polygon.ring_of(boundary)
    others = uow.session.query(PlantUnit).filter(
        PlantUnit.is_active.is_(True), PlantUnit.boundary.isnot(None)
    )
    for other in others:
        if other.id != own_id and geo_polygon.overlap(
            ring, geo_polygon.ring_of(other.boundary)
        ):
            raise HTTPException(
                status_code=409,
                detail=f"This outline overlaps {other.name}. Outlines cannot share ground.",
            )


@router.get("/locate")
def locate_point(
    latitude: float = Query(ge=-90, le=90),
    longitude: float = Query(ge=-180, le=180),
    _: User = Depends(get_current_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Which place does this point count as? For checking a drawn outline before staff
    rely on it. {"plant_unit_id": null} means off site."""
    unit = plant_unit_service.find_unit(uow.session, latitude, longitude)
    return {
        "plant_unit_id": unit.id if unit else None,
        "name": unit.name if unit else None,
    }


def _save(uow: AbstractUnitOfWork, row: PlantUnit) -> PlantUnit:
    try:
        uow.session.add(row)
        uow.commit()
    except IntegrityError:
        uow.rollback()
        raise HTTPException(
            status_code=409, detail="A plant unit with that name or code already exists"
        ) from None
    uow.session.refresh(row)
    return row


@router.post("/", response_model=PlantUnitOut, status_code=201)
def create_plant_unit(
    body: PlantUnitIn,
    _: User = Depends(require("plants:plant_unit:write")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Owner only."""
    values = _centre_on_boundary(body.model_dump(exclude_none=True))
    _no_overlap(uow, values.get("boundary") if body.is_active else None)
    return _save(uow, PlantUnit(**values))


@router.put("/{unit_id}", response_model=PlantUnitOut)
def update_plant_unit(
    unit_id: UUID,
    body: PlantUnitIn,
    _: User = Depends(require("plants:plant_unit:write")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Owner only. Switch a unit off with is_active=false; units are never deleted."""
    row = uow.session.get(PlantUnit, unit_id)
    if not row:
        raise HTTPException(status_code=404, detail="Plant unit not found")
    values = body.model_dump(
        exclude={"kind", "has_till", "require_till", "boundary", "state"}
    )
    if (
        "boundary" in body.model_fields_set
    ):  # sent: set it, or null to go back to the circle
        values["boundary"] = (
            body.model_dump()["boundary"] if body.boundary is not None else None
        )
        _centre_on_boundary(values)
    elif row.boundary:  # an old client that only knows circles must not move the centre
        _centre_on_boundary({"boundary": row.boundary} | {}) and values.update(
            _centre_on_boundary({"boundary": row.boundary})
        )
    boundary = values.get("boundary", row.boundary)
    _no_overlap(uow, boundary if body.is_active else None, row.id)
    for k, v in values.items():
        setattr(row, k, v)
    if body.state is not None:  # left out keeps it; "" clears it
        row.state = body.state.strip() or None
    for k in ("kind", "has_till", "require_till"):
        if getattr(body, k) is not None:
            setattr(row, k, getattr(body, k))
    return _save(uow, row)
