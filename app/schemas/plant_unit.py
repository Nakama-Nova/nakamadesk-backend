from datetime import datetime
from typing import Annotated, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services import geo_polygon

Latitude = Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]
Longitude = Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)]


class Boundary(BaseModel):
    """A closed loop drawn on the map (GeoJSON Polygon, [longitude, latitude] corners)."""

    type: Literal["Polygon"]
    coordinates: list[list[list[float]]]

    @field_validator("coordinates")
    @classmethod
    def one_closed_simple_ring(cls, v):
        if len(v) != 1:
            raise ValueError("give one outline (no holes)")
        geo_polygon.validate(v[0])
        return v


class PlantUnitIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=10)
    latitude: Latitude
    longitude: Longitude
    radius_m: float = Field(gt=0, le=5000, allow_inf_nan=False)
    is_active: bool = True
    # plant (default) or shop. Left out on an update, the stored value is kept.
    kind: Optional[Literal["plant", "shop"]] = None
    state: Optional[str] = Field(
        default=None, max_length=40
    )  # blank on an update clears it
    has_till: Optional[bool] = None
    # Refuse in-store bills here while no till shift is open. Needs has_till.
    require_till: Optional[bool] = None
    # The outline on the map. Left out on an update the stored one is kept; null removes it
    # (the circle is used again).
    boundary: Optional[Boundary] = None

    @model_validator(mode="after")
    def till_needed(self):
        if self.require_till and self.has_till is False:
            raise ValueError("require_till needs has_till")
        return self

    @field_validator("name", "code")
    @classmethod
    def strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("cannot be blank")
        return v

    @field_validator("code")
    @classmethod
    def upper(cls, v: str) -> str:
        return v.upper()


class PlantUnitOut(PlantUnitIn):
    id: UUID
    kind: Literal["plant", "shop"] = "plant"
    has_till: bool = False
    require_till: bool = False
    created_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class GeoPointIn(BaseModel):
    """Where a person's own phone says it is, when they check themselves in or out."""

    latitude: Latitude
    longitude: Longitude
    accuracy_m: float = Field(ge=0, allow_inf_nan=False)


class CardScanIn(BaseModel):
    """A manager scanning a staff ID card QR, with the manager's phone position."""

    card: str = Field(min_length=10, max_length=120)
    status: str = "present"  # present or half-day
    latitude: Latitude
    longitude: Longitude
    accuracy_m: float = Field(ge=0, allow_inf_nan=False)
    client_id: Optional[UUID] = None


class RfidIn(BaseModel):
    uid: str = Field(min_length=6, max_length=60)  # as printed by the reader
    label: Optional[str] = Field(default=None, max_length=60)


class CredentialOut(BaseModel):
    id: UUID
    kind: str
    label: Optional[str] = None
    created_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class CardIssued(BaseModel):
    card: str  # what the QR carries; shown once, only its hash is kept


class GeoAttendanceIn(BaseModel):
    """A manager marking one person present, with the manager's phone position."""

    user_id: UUID
    status: str = "present"  # present or half-day
    latitude: Latitude
    longitude: Longitude
    accuracy_m: float = Field(ge=0, allow_inf_nan=False)
    client_id: Optional[UUID] = None  # idempotency, as on POST /attendance/

    @field_validator("status")
    @classmethod
    def status_ok(cls, v: str) -> str:
        if v not in ("present", "half-day"):
            raise ValueError("status must be present or half-day")
        return v
