"""Agreements with private parties for a demolition: drafted from a template, rewritten
freely, approved and signed by the owner, then signed on paper by both sides.

The approval names the revision that was read, so wording changed in between is never
signed unseen. Signature pictures are copied onto the agreement when used.
"""

import io
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from app.models.demolition import (
    DemoAgreement,
    DemoBuilding,
    DemoDue,
    DemoPayment,
    UserSignature,
)
from app.models.user import User
from app.services import audit, letter_service, media_service
from app.services.labour_service import today
from app.services.letter_pdf_service import amount_in_words, day, money

MOST_SIGNED_FILES = 10
SIGNATURE_SIDE = 800
BLANK = "____________"


def _now():
    return datetime.now(timezone.utc)


def name_of(db: Session, user_id) -> Optional[str]:
    u = db.get(User, user_id) if user_id else None
    return (u.full_name or u.username) if u else None


# -------------------------------------------------------------- own signature
def get_signature(db: Session, user_id, store=None) -> bytes:
    row = db.get(UserSignature, user_id)
    if row:
        try:
            return media_service.read_private(
                row.storage_key, media_service.MAX_BYTES["image"], store
            )
        except KeyError:
            pass
    raise HTTPException(status_code=404, detail="No signature uploaded yet")


def printer(db: Session, user, store=None):
    """(name, signature picture or None) of whoever prints a report: the picture is theirs only,
    and without one the line is left to sign by hand."""
    try:
        picture = get_signature(db, user.id, store)
    except HTTPException:
        picture = None
    return (user.full_name or user.username), picture


def save_signature(db: Session, user_id, data: bytes, content_type: str, store=None):
    kind, _ = media_service.validate(content_type, data)
    if kind != "image":
        raise HTTPException(status_code=415, detail="Send a JPG, PNG or WebP picture")
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img).convert("RGBA")
            img.thumbnail((SIGNATURE_SIDE, SIGNATURE_SIDE))
            out = io.BytesIO()
            img.save(out, "PNG")  # re-encoded: no camera tags are kept
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Not a valid image") from None
    key = f"{media_service.PRIVATE_PREFIX}signatures/{user_id}/{uuid.uuid4().hex}.png"
    media_service.save_private(key, out.getvalue(), "image/png", store)
    row = db.get(UserSignature, user_id)
    old = row.storage_key if row else None
    if row:
        row.storage_key, row.uploaded_at = key, _now()
    else:
        db.add(UserSignature(user_id=user_id, storage_key=key))
    audit.record(db, user_id, "user_signatures", user_id, "upload")
    db.commit()
    if old:
        media_service.delete_private(old, store)


def remove_signature(db: Session, user_id, store=None) -> None:
    row = db.get(UserSignature, user_id)
    if not row:
        return
    key = row.storage_key
    db.delete(row)
    audit.record(db, user_id, "user_signatures", user_id, "remove")
    db.commit()
    media_service.delete_private(key, store)


def _copy_signature(db: Session, user_id, agreement_id, who: str, store) -> str:
    data = get_signature(db, user_id, store)
    key = (
        f"{media_service.PRIVATE_PREFIX}agreements/{agreement_id}/"
        f"{who}-{uuid.uuid4().hex}.png"
    )
    media_service.save_private(key, data, "image/png", store)
    return key


# ------------------------------------------------------------------- template
def _one_line(text) -> str:
    return " ".join((text or BLANK).split())


def template(db: Session, b: DemoBuilding) -> dict:
    """A starting wording filled from the building. Every line of it can be rewritten."""
    shop = letter_service.get_profile(db)
    we_pay = b.direction == "we_pay"
    paid = (
        db.query(DemoPayment)
        .filter(
            DemoPayment.building_id == b.id,
            DemoPayment.voided_at.is_(None),
            DemoPayment.purpose == "price",
        )
        .order_by(DemoPayment.paid_on, DemoPayment.created_at)
        .all()
    )
    dues = (
        db.query(DemoDue)
        .filter(DemoDue.building_id == b.id)
        .order_by(DemoDue.due_date)
        .all()
    )
    total = sum((p.amount for p in paid), Decimal(0))
    amount = f"{money(b.agreed_amount)} ({amount_in_words(b.agreed_amount)})"
    payer = "Contractor" if we_pay else "Owner"

    opening = (
        f"This agreement is made on {day(b.agreement_date or today())} between "
        f"{shop['name']}, {_one_line(shop.get('address'))} (the \"Contractor\") and "
        f"{b.client_name or BLANK}, son/daughter/wife of {BLANK}, residing at {BLANK}, "
        f'phone {b.contact or BLANK}, ID proof {BLANK} (the "Owner").'
    )
    prop = (
        f'The Owner is the lawful owner of the building "{b.name}" at '
        f"{_one_line(b.address)} and has full right to have it taken down."
    )
    if we_pay:
        deal = (
            "The Owner sells to the Contractor the materials of the building, to be "
            f"severed and removed by the Contractor, for a total price of {amount}."
        )
        materials = (
            "All doors, windows, frames, beams, wood, iron, bricks and other materials "
            f"of the building belong to the Contractor, except: {BLANK}."
        )
    else:
        deal = (
            "The Contractor shall demolish the building and clear the site, and the "
            f"Owner shall pay the Contractor {amount}."
        )
        materials = f"The salvaged materials shall belong to: {BLANK}."
    lines = [
        f"- Paid on {day(p.paid_on)}: {money(p.amount)} by {p.method}"
        + (f", reference {p.reference}" if p.reference else "")
        for p in paid
    ]
    if paid:
        lines.append(
            f"- Paid so far: {money(total)}. Balance: {money(b.agreed_amount - total)}."
        )
    lines += [
        f"- Due on {day(d.due_date)}: {money(d.amount)}"
        + (f" ({d.note})" if d.note else "")
        for d in dues
    ]
    if not dues:
        lines.append(f"- The balance shall be paid by the {payer} on {BLANK}.")
    clauses = [
        ("Property", prop),
        ("Consideration", deal),
        ("Payment", "\n".join(lines)),
        (
            "Materials and land",
            f"{materials} This agreement gives no right or title in the land, which "
            "stays with the Owner.",
        ),
        (
            "Time",
            "The Contractor shall finish the work and clear the site by "
            f"{day(b.deadline) if b.deadline else BLANK}. Delay caused by rain, a "
            "government order or the Owner is added to this time.",
        ),
        (
            "Owner's duties",
            "The Owner shall hand over the building vacant, settle all tenants, "
            "co-owners, heirs, loans and tax dues, disconnect electricity, water and "
            "gas, obtain any demolition permission from the panchayat or municipality, "
            "and give free access.",
        ),
        (
            "Safety and damage",
            "The Contractor shall take reasonable care of workers, neighbours and the "
            "public, and shall make good damage to neighbouring property caused by its "
            "work.",
        ),
        (
            "Title",
            "If anyone else claims the building or its materials, or the work is "
            "stopped for a defect in the Owner's right, the Owner shall refund the "
            "money received and make good the Contractor's loss.",
        ),
        (
            "Disputes",
            "The parties shall first try to settle any dispute by discussion, failing "
            f"which the courts at {BLANK} shall have jurisdiction.",
        ),
    ]
    text = [opening] + [f"{i}. {h}\n{t}" for i, (h, t) in enumerate(clauses, 1)]
    text.append(
        "Both parties have read and understood this agreement and sign it willingly."
    )
    title = (
        "Agreement for sale and removal of building materials"
        if we_pay
        else "Demolition work agreement"
    )
    return {"title": title, "body": "\n\n".join(text)}


# ------------------------------------------------------------------ lifecycle
def get(db: Session, agreement_id, lock: bool = False) -> DemoAgreement:
    q = db.query(DemoAgreement).filter(DemoAgreement.id == agreement_id)
    row = (q.with_for_update() if lock else q).first()
    if not row:
        raise HTTPException(status_code=404, detail="Agreement not found")
    return row


def _need(row: DemoAgreement, *states) -> None:
    if row.status not in states:
        raise HTTPException(
            status_code=409, detail=f"This agreement is {row.status}: not possible now"
        )


def _private(b: DemoBuilding) -> None:
    if b.client_kind != "private":
        raise HTTPException(
            status_code=409,
            detail="Government work is signed on the department's own agreement",
        )
    if not (b.client_name or "").strip():
        raise HTTPException(
            status_code=422, detail="Add the other party's name to the building first"
        )


def create(db: Session, b: DemoBuilding, title, body, user_id) -> DemoAgreement:
    """`b` must be locked, so two people cannot both start one."""
    _private(b)
    mine = db.query(DemoAgreement).filter(DemoAgreement.building_id == b.id).all()
    if any(a.status != "cancelled" for a in mine):
        raise HTTPException(
            status_code=409, detail="This building already has an agreement"
        )
    start = template(db, b)
    n = max((int(a.number.rsplit("-", 1)[1]) for a in mine), default=0) + 1
    row = DemoAgreement(
        building_id=b.id,
        number=f"AGR-{b.code}-{n}",
        title=title or start["title"],
        body=body or start["body"],
        prepared_by=user_id,
        signed_files=[],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _done(db: Session, row: DemoAgreement) -> DemoAgreement:
    row.updated_at = _now()
    db.commit()
    db.refresh(row)
    return row


def edit(db: Session, row: DemoAgreement, data, approver: bool) -> DemoAgreement:
    _need(row, "draft", "pending")
    if row.status == "pending" and not approver:
        raise HTTPException(
            status_code=409,
            detail="It is waiting for approval: only the approver can change it now",
        )
    if data.revision != row.revision:
        raise HTTPException(
            status_code=409, detail="Someone else changed it: open it again"
        )
    row.title, row.body = data.title, data.body
    row.revision += 1
    return _done(db, row)


def submit(db: Session, row: DemoAgreement, user_id, store=None) -> DemoAgreement:
    _need(row, "draft")
    row.status, row.submitted_by, row.submitted_at = "pending", user_id, _now()
    row.return_note = None
    row.preparer_signature_key = (
        _copy_signature(db, user_id, row.id, "preparer", store)
        if db.get(UserSignature, user_id)
        else None
    )
    return _done(db, row)


def snapshot(db: Session, row: DemoAgreement, b: DemoBuilding) -> dict:
    """Everything on the page besides the wording."""
    preparer = row.submitted_by if row.submitted_by != row.approved_by else None
    return {
        "letterhead": letter_service.get_profile(db),
        "party_name": b.client_name,
        "approver_name": name_of(db, row.approved_by),
        "preparer_name": name_of(db, preparer),
    }


def approve(db, row: DemoAgreement, b: DemoBuilding, revision, user_id, store=None):
    _need(row, "draft", "pending")
    _private(b)
    if revision != row.revision:
        raise HTTPException(
            status_code=409, detail="The wording changed: read it again before signing"
        )
    if not db.get(UserSignature, user_id):
        raise HTTPException(status_code=409, detail="Upload your signature first")
    row.approver_signature_key = _copy_signature(db, user_id, row.id, "approver", store)
    row.status, row.approved_by, row.approved_at = "approved", user_id, _now()
    row.return_note = None
    row.payload = snapshot(db, row, b)
    audit.record(
        db,
        user_id,
        "demo_agreements",
        row.id,
        "approve",
        new={"number": row.number, "title": row.title, "body": row.body},
    )
    return _done(db, row)


def _back_to_draft(row: DemoAgreement) -> None:
    row.status = "draft"
    row.revision += 1
    row.approved_by = row.approved_at = row.approver_signature_key = None
    row.preparer_signature_key = row.submitted_by = row.submitted_at = None
    row.payload = None


def send_back(db, row: DemoAgreement, note: str, user_id) -> DemoAgreement:
    _need(row, "pending")
    _back_to_draft(row)
    row.return_note = note
    audit.record(
        db, user_id, "demo_agreements", row.id, "send_back", new={"note": note}
    )
    return _done(db, row)


def reopen(db, row: DemoAgreement, user_id) -> DemoAgreement:
    """Take the approval off to rewrite it. A copy both sides signed cannot be reopened."""
    _need(row, "approved")
    _back_to_draft(row)
    audit.record(db, user_id, "demo_agreements", row.id, "reopen")
    return _done(db, row)


def cancel(db, row: DemoAgreement, reason: str, user_id) -> DemoAgreement:
    _need(row, "pending", "approved", "signed")
    if row.payload is None:  # never approved: keep who it was with
        row.payload = snapshot(db, row, db.get(DemoBuilding, row.building_id))
    row.status, row.cancelled_at, row.cancel_reason = "cancelled", _now(), reason
    audit.record(
        db, user_id, "demo_agreements", row.id, "cancel", new={"reason": reason}
    )
    return _done(db, row)


def delete(db: Session, row: DemoAgreement, user_id) -> None:
    _need(row, "draft")
    audit.record(
        db,
        user_id,
        "demo_agreements",
        row.id,
        "delete",
        old={"number": row.number, "body": row.body},
    )
    db.delete(row)
    db.commit()


# ---------------------------------------------------------- the signed copy
def add_signed(
    db, row: DemoAgreement, data, content_type, signed_on: date, user_id, store=None
):
    """A photo or PDF of the printout after both sides signed it."""
    _need(row, "approved", "signed")
    if signed_on > today():
        raise HTTPException(status_code=422, detail="That day has not come yet")
    if len(row.signed_files) >= MOST_SIGNED_FILES:
        raise HTTPException(status_code=409, detail="Too many files on this agreement")
    if content_type == "application/pdf":
        if len(data) > media_service.MAX_BYTES["image"]:
            raise HTTPException(status_code=413, detail="File too large (max 10 MB)")
        if not data.startswith(b"%PDF-"):
            raise HTTPException(status_code=400, detail="Not a valid PDF")
        ext, kept = "pdf", data
    else:
        kind, ext = media_service.validate(content_type, data)
        if kind != "image":
            raise HTTPException(status_code=415, detail="Send a picture or a PDF")
        ext, kept, content_type = media_service.optimise_image(ext, data)
    key = (
        f"{media_service.PRIVATE_PREFIX}agreements/{row.id}/"
        f"signed-{uuid.uuid4().hex}.{ext}"
    )
    media_service.save_private(key, kept, content_type, store)
    row.signed_files = row.signed_files + [{"key": key, "content_type": content_type}]
    row.status, row.signed_on = "signed", signed_on
    audit.record(db, user_id, "demo_agreements", row.id, "signed_copy")
    return _done(db, row)


def signed_file(row: DemoAgreement, index: int, store=None):
    if not 0 <= index < len(row.signed_files):
        raise HTTPException(status_code=404, detail="File not found")
    f = row.signed_files[index]
    try:
        data = media_service.read_private(
            f["key"], media_service.MAX_BYTES["image"], store
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="File not found") from None
    return data, f["content_type"]
