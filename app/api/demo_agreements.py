"""Demolition agreements with private parties, and each person's own signature picture.

Whoever may write on a building drafts; only a holder of demolition:agreement:approve
(the owner) approves, signs, sends back, reopens or cancels.
"""

from datetime import date, datetime
from typing import List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam import service as iam
from app.iam.service import Access, require, require_place
from app.models.demolition import DemoAgreement, DemoBuilding
from app.models.user import User
from app.services import demo_agreement_pdf, demolition_service, media_service
from app.services import demo_agreement_service as svc
from app.services.object_store import S3Store, get_store_or_none

router = APIRouter(prefix="/demolition", tags=["Demolition agreements"])

READ, WRITE = "demolition:building:read", "demolition:building:write"
APPROVE = "demolition:agreement:approve"
SIGNATURE = "people:signature:write"
Status = Literal["draft", "pending", "approved", "signed", "cancelled"]


class DraftIn(BaseModel):
    title: Optional[str] = Field(default=None, min_length=3, max_length=160)
    body: Optional[str] = Field(default=None, min_length=20, max_length=20000)


class EditIn(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    body: str = Field(min_length=20, max_length=20000)
    revision: int


class RevisionIn(BaseModel):
    revision: int


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


class AgreementOut(BaseModel):
    id: UUID
    building_id: UUID
    building_code: str
    building_name: str
    party_name: Optional[str]
    number: str
    status: Status
    title: str
    body: str
    revision: int
    prepared_by_name: Optional[str]
    updated_at: datetime
    submitted_at: Optional[datetime]
    approved_by_name: Optional[str]
    approved_at: Optional[datetime]
    return_note: Optional[str]
    cancel_reason: Optional[str]
    signed_on: Optional[date]
    signed_files: List[str]  # the content type of each uploaded signed page


def _out(db: Session, row: DemoAgreement) -> dict:
    b = db.get(DemoBuilding, row.building_id)
    columns = set(DemoAgreement.__table__.columns.keys())
    return {
        **{k: getattr(row, k) for k in AgreementOut.model_fields if k in columns},
        "building_code": b.code,
        "building_name": b.name,
        "party_name": (row.payload or {}).get("party_name") or b.client_name,
        "prepared_by_name": svc.name_of(db, row.prepared_by),
        "approved_by_name": svc.name_of(db, row.approved_by),
        "signed_files": [f["content_type"] for f in row.signed_files],
    }


def _building(db, acc: Access, building_id, lock=False) -> DemoBuilding:
    b = demolition_service.get(db, building_id, lock)
    acc.check(b.place_id)
    return b


def _mine(db, acc: Access, agreement_id, lock=False) -> DemoAgreement:
    row = svc.get(db, agreement_id, lock)
    _building(db, acc, row.building_id)
    return row


# -------------------------------------------------------------- own signature
@router.get("/my-signature")
def my_signature(
    user: User = Depends(require(SIGNATURE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    return Response(
        content=svc.get_signature(db, user.id, store),
        media_type="image/png",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.put("/my-signature", status_code=204)
def upload_signature(
    file: UploadFile = File(...),
    user: User = Depends(require(SIGNATURE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    data = file.file.read(media_service.max_read_size())
    svc.save_signature(db, user.id, data, file.content_type or "", store)
    return Response(status_code=204)


@router.delete("/my-signature", status_code=204)
def delete_signature(
    user: User = Depends(require(SIGNATURE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    svc.remove_signature(db, user.id, store)
    return Response(status_code=204)


# ------------------------------------------------------------------ reading
@router.get("/agreements", response_model=List[AgreementOut])
def agreements(
    status: Optional[Status] = Query(default=None),
    building_id: Optional[UUID] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    """All agreements in the caller's places; ?status=pending is the approval list."""
    q = db.query(DemoAgreement).join(
        DemoBuilding, DemoBuilding.id == DemoAgreement.building_id
    )
    q = acc.narrow(q, DemoBuilding.place_id)
    if status:
        q = q.filter(DemoAgreement.status == status)
    if building_id:
        q = q.filter(DemoAgreement.building_id == building_id)
    rows = q.order_by(DemoAgreement.updated_at.desc(), DemoAgreement.id).limit(limit)
    return [_out(db, r) for r in rows]


@router.get("/agreements/{agreement_id}", response_model=AgreementOut)
def agreement(
    agreement_id: UUID,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
):
    return _out(db, _mine(db, acc, agreement_id))


@router.get("/agreements/{agreement_id}/pdf")
def agreement_pdf(
    agreement_id: UUID,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    row = _mine(db, acc, agreement_id)
    payload = row.payload or svc.snapshot(
        db, row, db.get(DemoBuilding, row.building_id)
    )
    return Response(
        content=demo_agreement_pdf.render(row, payload, store),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{row.number}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/buildings/{building_id}/agreement-template", response_model=DraftIn)
def agreement_template(
    building_id: UUID,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    """The starting wording as it would be filled today, to begin again from."""
    return svc.template(db, _building(db, acc, building_id))


# ------------------------------------------------------------------ writing
@router.post(
    "/buildings/{building_id}/agreements",
    response_model=AgreementOut,
    status_code=201,
)
def draft_agreement(
    building_id: UUID,
    body: DraftIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    b = _building(db, acc, building_id, lock=True)
    return _out(db, svc.create(db, b, body.title, body.body, acc.user.id))


@router.put("/agreements/{agreement_id}", response_model=AgreementOut)
def rewrite_agreement(
    agreement_id: UUID,
    body: EditIn,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    row = _mine(db, acc, agreement_id, lock=True)
    return _out(db, svc.edit(db, row, body, iam.allowed(db, acc.user, APPROVE)))


@router.delete("/agreements/{agreement_id}", status_code=204)
def delete_agreement(
    agreement_id: UUID,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
):
    svc.delete(db, _mine(db, acc, agreement_id, lock=True), acc.user.id)
    return Response(status_code=204)


@router.post("/agreements/{agreement_id}/submit", response_model=AgreementOut)
def submit_agreement(
    agreement_id: UUID,
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    row = _mine(db, acc, agreement_id, lock=True)
    return _out(db, svc.submit(db, row, acc.user.id, store))


@router.post("/agreements/{agreement_id}/approve", response_model=AgreementOut)
def approve_agreement(
    agreement_id: UUID,
    body: RevisionIn,
    user: User = Depends(require(APPROVE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    row = svc.get(db, agreement_id, lock=True)
    b = db.get(DemoBuilding, row.building_id)
    return _out(db, svc.approve(db, row, b, body.revision, user.id, store))


@router.post("/agreements/{agreement_id}/send-back", response_model=AgreementOut)
def send_back_agreement(
    agreement_id: UUID,
    body: ReasonIn,
    user: User = Depends(require(APPROVE)),
    db: Session = Depends(get_db),
):
    row = svc.get(db, agreement_id, lock=True)
    return _out(db, svc.send_back(db, row, body.reason.strip(), user.id))


@router.post("/agreements/{agreement_id}/reopen", response_model=AgreementOut)
def reopen_agreement(
    agreement_id: UUID,
    user: User = Depends(require(APPROVE)),
    db: Session = Depends(get_db),
):
    return _out(db, svc.reopen(db, svc.get(db, agreement_id, lock=True), user.id))


@router.post("/agreements/{agreement_id}/cancel", response_model=AgreementOut)
def cancel_agreement(
    agreement_id: UUID,
    body: ReasonIn,
    user: User = Depends(require(APPROVE)),
    db: Session = Depends(get_db),
):
    row = svc.get(db, agreement_id, lock=True)
    return _out(db, svc.cancel(db, row, body.reason.strip(), user.id))


@router.post(
    "/agreements/{agreement_id}/signed-copy",
    response_model=AgreementOut,
    status_code=201,
)
def upload_signed_copy(
    agreement_id: UUID,
    file: UploadFile = File(...),
    signed_on: date = Form(...),
    acc: Access = Depends(require_place(WRITE)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    row = _mine(db, acc, agreement_id, lock=True)
    data = file.file.read(media_service.max_read_size())
    kind = file.content_type or ""
    return _out(db, svc.add_signed(db, row, data, kind, signed_on, acc.user.id, store))


@router.get("/agreements/{agreement_id}/signed-copy/{index}")
def signed_copy(
    agreement_id: UUID,
    index: int,
    acc: Access = Depends(require_place(READ)),
    db: Session = Depends(get_db),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    row = _mine(db, acc, agreement_id)
    data, content_type = svc.signed_file(row, index, store)
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )
