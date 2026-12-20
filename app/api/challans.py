"""
Delivery challans (DC-2026-27-0001): the paper that goes with goods when no bill does.
Whoever may see sales may see and print them, whoever may make a sale may issue one, and
whoever may edit a sale may cancel one.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.deps import get_uow
from app.iam.service import require
from app.models.challan import DeliveryChallan
from app.models.sale import Sale
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.cancel import CancelRequest
from app.services import challan_pdf_service
from app.services.letter_service import get_profile, numbered
from app.services.profit_service import india_today

router = APIRouter(prefix="/challans", tags=["Delivery challans"])


class ChallanLine(BaseModel):
    description: str = Field(min_length=1, max_length=300)
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=3)
    unit: str = Field(default="pcs", min_length=1, max_length=12)
    value: Optional[Decimal] = Field(
        default=None, ge=0, max_digits=12, decimal_places=2
    )


class ChallanIn(BaseModel):
    reason: Literal["delivery", "job_work", "transfer", "approval", "other"]
    party_name: str = Field(min_length=1, max_length=120)
    party_phone: Optional[str] = Field(default=None, max_length=40)
    party_address: Optional[str] = Field(default=None, max_length=300)
    party_gstin: Optional[str] = Field(default=None, max_length=20)
    vehicle_no: Optional[str] = Field(default=None, max_length=20)
    driver_name: Optional[str] = Field(default=None, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=1000)
    lines: List[ChallanLine] = Field(min_length=1, max_length=50)
    sale_id: Optional[UUID] = None
    issued_on: Optional[date] = None

    @field_validator("party_name")
    @classmethod
    def _named(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Say who the goods are going to")
        return v.strip()


class ChallanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    number: str
    issued_on: date
    reason: str
    party_name: str
    vehicle_no: Optional[str]
    lines: list
    cancelled_at: Optional[datetime]
    cancel_reason: Optional[str]


def _find(uow, challan_id: UUID, lock: bool = False) -> DeliveryChallan:
    challan = uow.session.get(DeliveryChallan, challan_id, with_for_update=lock)
    if not challan:
        raise HTTPException(status_code=404, detail="Challan not found")
    return challan


@router.post("", response_model=ChallanOut, status_code=201)
def issue(
    data: ChallanIn,
    user: User = Depends(require("sales:sale:create")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    with uow:
        db = uow.session
        if data.sale_id and not db.get(Sale, data.sale_id):
            raise HTTPException(status_code=404, detail="Bill not found")
        issued_on = data.issued_on or india_today()
        challan = DeliveryChallan(
            number=numbered(db, "DC", issued_on),
            issued_on=issued_on,
            letterhead=get_profile(db),
            lines=[x.model_dump(mode="json") for x in data.lines],
            created_by=user.id,
            **data.model_dump(exclude={"lines", "issued_on"}),
        )
        db.add(challan)
        uow.commit()
        return ChallanOut.model_validate(challan)


@router.get("", response_model=List[ChallanOut])
def list_challans(
    search: Optional[str] = Query(default=None, max_length=120),
    user: User = Depends(require("sales:sale:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The latest 200, newest first. `search` matches the name or the number."""
    with uow:
        query = uow.session.query(DeliveryChallan)
        if search:
            query = query.filter(
                DeliveryChallan.party_name.icontains(search, autoescape=True)
                | DeliveryChallan.number.icontains(search, autoescape=True)
            )
        rows = query.order_by(DeliveryChallan.created_at.desc()).limit(200).all()
        return [ChallanOut.model_validate(x) for x in rows]


@router.get("/{challan_id}/pdf")
def challan_pdf(
    challan_id: UUID,
    user: User = Depends(require("sales:sale:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    with uow:
        challan = _find(uow, challan_id)
        return Response(
            content=challan_pdf_service.render(challan),
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{challan.number}.pdf"'},
        )


class ReturnIn(BaseModel):
    line: int = Field(ge=0, description="Position of the line on the challan, from 0")
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=3)
    returned_on: Optional[date] = None
    note: Optional[str] = Field(default=None, max_length=200)


@router.post("/{challan_id}/returns", response_model=ChallanOut)
def record_return(
    challan_id: UUID,
    data: ReturnIn,
    user: User = Depends(require("sales:sale:create")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Goods that came back (work sent to a carver, goods on approval). Each return is kept
    on its line with its date; the total can never pass what went out."""
    with uow:
        challan = _find(uow, challan_id, lock=True)
        if challan.cancelled_at:
            raise HTTPException(status_code=409, detail="This challan is cancelled")
        lines = [dict(x) for x in challan.lines]
        if data.line >= len(lines):
            raise HTTPException(status_code=404, detail="No such line on this challan")
        line = lines[data.line]
        back = Decimal(str(line.get("returned") or 0)) + data.quantity
        if back > Decimal(str(line["quantity"])):
            raise HTTPException(
                status_code=422,
                detail=f"Only {line['quantity']} {line['unit']} went out on this line",
            )
        line["returned"] = str(back)
        line["returns"] = list(line.get("returns") or []) + [
            {
                "on": (data.returned_on or india_today()).isoformat(),
                "quantity": str(data.quantity),
                "note": (data.note or "").strip() or None,
            }
        ]
        challan.lines = lines  # a new list, so the change is saved
        uow.commit()
        return ChallanOut.model_validate(challan)


@router.post("/{challan_id}/cancel", response_model=ChallanOut)
def cancel(
    challan_id: UUID,
    data: CancelRequest,
    user: User = Depends(require("sales:sale:edit")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    with uow:
        challan = _find(uow, challan_id, lock=True)
        if challan.cancelled_at:
            raise HTTPException(status_code=409, detail="Already cancelled")
        challan.cancelled_at = datetime.now(timezone.utc)
        challan.cancel_reason = data.reason
        uow.commit()
        return ChallanOut.model_validate(challan)
