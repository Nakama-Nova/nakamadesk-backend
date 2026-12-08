from datetime import date, datetime
from decimal import Decimal
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Form = Literal["log", "sawn"]
Seasoning = Literal["green", "air_dried", "kiln_dried"]
Dim = Field(default=None, gt=0, le=10000, max_digits=8, decimal_places=2)


class SpeciesIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    local_name: Optional[str] = Field(default=None, max_length=80)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def strip(cls, v):
        if not v.strip():
            raise ValueError("cannot be blank")
        return v.strip()


class SpeciesOut(SpeciesIn):
    id: UUID
    model_config = ConfigDict(from_attributes=True)


class GradeIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    sort_order: int = Field(default=0, ge=0, le=1000)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def strip(cls, v):
        if not v.strip():
            raise ValueError("cannot be blank")
        return v.strip()


class GradeOut(GradeIn):
    id: UUID
    model_config = ConfigDict(from_attributes=True)


class LicenceIn(BaseModel):
    """A yard's timber licence number; blank takes it off."""

    licence_no: Optional[str] = Field(default=None, max_length=60)

    @field_validator("licence_no")
    @classmethod
    def tidy(cls, v):
        return (v or "").strip() or None


class PriceIn(BaseModel):
    species_id: UUID
    grade_id: Optional[UUID] = None  # left out: any grade
    form: Form
    unit: Literal["cft", "rft", "piece", "kg"]
    rate: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class PriceOut(PriceIn):
    id: UUID
    species: str
    grade: Optional[str] = None


class Measures(BaseModel):
    form: Form
    length_ft: Decimal = Field(gt=0, le=100, max_digits=8, decimal_places=2)
    width_in: Optional[Decimal] = Dim
    thickness_in: Optional[Decimal] = Dim
    girth_in: Optional[Decimal] = Dim

    @model_validator(mode="after")
    def enough_measures(self):
        if self.form == "sawn" and not (self.width_in and self.thickness_in):
            raise ValueError("sawn timber needs width_in and thickness_in")
        if self.form == "log" and not self.girth_in:
            raise ValueError("a log needs girth_in")
        return self


class LotIn(Measures):
    species_id: UUID
    grade_id: Optional[UUID] = None
    pieces: int = Field(gt=0, le=100000)
    place_id: UUID
    bay: Optional[str] = Field(default=None, max_length=60)
    seasoning: Seasoning = "green"
    supplier_id: Optional[UUID] = None
    permit_no: Optional[str] = Field(default=None, max_length=80)
    permit_expiry: Optional[date] = None
    cost_total: Optional[Decimal] = Field(
        default=None, ge=0, max_digits=14, decimal_places=2
    )
    received_on: Optional[date] = None
    notes: Optional[str] = Field(default=None, max_length=300)


class MovementOut(BaseModel):
    id: UUID
    kind: str
    pieces_delta: int
    cft_delta: Decimal
    from_place_id: Optional[UUID] = None
    to_place_id: Optional[UUID] = None
    note: Optional[str] = None
    created_by: UUID
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class LotOut(BaseModel):
    id: UUID
    lot_code: str
    species_id: UUID
    grade_id: Optional[UUID] = None
    form: str
    length_ft: Decimal
    width_in: Optional[Decimal] = None
    thickness_in: Optional[Decimal] = None
    girth_in: Optional[Decimal] = None
    received_pieces: int
    pieces: int
    received_cft: Decimal
    cft: Decimal
    m3: Decimal = Decimal("0")  # cft left, in cubic metres
    place_id: UUID
    bay: Optional[str] = None
    seasoning: str
    seasoning_changed_on: Optional[date] = None
    supplier_id: Optional[UUID] = None
    permit_no: Optional[str] = None
    permit_expiry: Optional[date] = None
    permit_expired: bool = False
    cost_total: Optional[Decimal] = None
    received_on: date
    status: str
    notes: Optional[str] = None
    source_lot_id: Optional[UUID] = None
    movements: List[MovementOut] = []
    model_config = ConfigDict(from_attributes=True)


class CostIn(BaseModel):
    """What the whole lot cost; null takes the figure off."""

    cost_total: Optional[Decimal] = Field(ge=0, max_digits=14, decimal_places=2)


class MoveIn(BaseModel):
    place_id: UUID
    bay: Optional[str] = Field(default=None, max_length=60)
    note: Optional[str] = Field(default=None, max_length=200)


class TakeIn(BaseModel):
    pieces: int = Field(gt=0, le=100000)
    note: str = Field(
        min_length=3, max_length=200
    )  # which job, or why it is written off


class IssueIn(BaseModel):
    """Pieces to production: for a job, or with a note saying what for."""

    pieces: int = Field(gt=0, le=100000)
    job_id: Optional[UUID] = None
    note: Optional[str] = Field(default=None, min_length=3, max_length=200)

    @model_validator(mode="after")
    def says_what_for(self):
        if not self.job_id and not self.note:
            raise ValueError("choose the job, or say what the wood is for")
        return self


class JobReturnIn(BaseModel):
    job_id: UUID
    pieces: int = Field(gt=0, le=100000)


class OpenJob(BaseModel):
    id: UUID
    job_number: str
    what: str


class JobTimberRow(BaseModel):
    lot_id: UUID
    lot_code: str
    species: str
    form: str
    pieces: int
    cft: Decimal
    cost: Optional[Decimal] = None


class JobTimberOut(BaseModel):
    lots: List[JobTimberRow]
    cft: Decimal
    cost: Optional[Decimal] = None  # none for those who may not see timber
    without_cost: int = 0  # lots with no cost entered, left out of the total


class SawnIn(BaseModel):
    """One size that came off the saw."""

    pieces: int = Field(gt=0, le=100000)
    length_ft: Decimal = Field(gt=0, le=100, max_digits=8, decimal_places=2)
    width_in: Decimal = Field(gt=0, le=10000, max_digits=8, decimal_places=2)
    thickness_in: Decimal = Field(gt=0, le=10000, max_digits=8, decimal_places=2)
    grade_id: Optional[UUID] = None  # left out: the log's grade
    bay: Optional[str] = Field(default=None, max_length=60)


class ConvertIn(BaseModel):
    pieces: int = Field(gt=0, le=100000)  # logs put on the saw
    outputs: List[SawnIn] = Field(min_length=1, max_length=20)
    note: Optional[str] = Field(default=None, max_length=120)


class ConvertOut(BaseModel):
    source: LotOut
    lots: List[LotOut]
    taken_cft: Decimal
    sawn_cft: Decimal
    waste_cft: Decimal
    yield_percent: Decimal


class AdjustIn(BaseModel):
    counted_pieces: int = Field(ge=0, le=100000)
    note: str = Field(min_length=3, max_length=200)


class SeasoningIn(BaseModel):
    state: Seasoning
    on: Optional[date] = None


class MeasureOut(BaseModel):
    piece_cft: Decimal
    lot_cft: Decimal
    lot_m3: Decimal


class SummaryRow(BaseModel):
    species_id: UUID
    species: str
    place_id: UUID
    lots: int
    pieces: int
    cft: Decimal
    m3: Decimal
