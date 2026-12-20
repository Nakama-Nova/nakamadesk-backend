"""
Workshop progress photos attached to customer orders.

Stored privately (never served under /media) and exposed on /public/orders/{number}
only when the caller supplies the matching order_number + phone.
"""

import io
import uuid
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from app.models.order import Order
from app.models.order_progress_photo import OrderProgressPhoto
from app.services import media_service, public_service

MAX_PER_ORDER = 20
MAX_BYTES = media_service.MAX_BYTES["image"]

STAGES = (
    "timber_selected",
    "rough_carving",
    "hand_finishing",
    "polishing",
    "ready",
    "dispatch_crating",
)


def _key(order_id: UUID, photo_id: UUID) -> str:
    return f"{media_service.PRIVATE_PREFIX}order-progress/{order_id}/{photo_id}.jpg"


def _as_jpeg(content_type: str, data: bytes) -> bytes:
    if content_type == "model/gltf-binary":
        raise HTTPException(status_code=415, detail="Only JPG, PNG or WebP pictures")
    media_service.validate(content_type, data)
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((media_service.WEB_MAX_SIDE, media_service.WEB_MAX_SIDE))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=85)
    except (OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(status_code=400, detail="Not a valid image") from None
    return out.getvalue()


def _clean_stage(stage: str) -> str:
    cleaned = (stage or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Stage is required")
    if len(cleaned) > 40:
        raise HTTPException(status_code=400, detail="Stage is too long (max 40 chars)")
    return cleaned


def _clean_note(note: Optional[str]) -> Optional[str]:
    if note is None:
        return None
    cleaned = note.strip()
    if not cleaned:
        return None
    if len(cleaned) > 300:
        raise HTTPException(status_code=400, detail="Note is too long (max 300 chars)")
    return cleaned


def list_for_order(db: Session, order_id: UUID) -> list[OrderProgressPhoto]:
    return (
        db.query(OrderProgressPhoto)
        .filter(OrderProgressPhoto.order_id == order_id)
        .order_by(OrderProgressPhoto.created_at.asc())
        .all()
    )


def add(
    db: Session,
    order_id: UUID,
    stage: str,
    note: Optional[str],
    content_type: str,
    data: bytes,
    user_id: Optional[UUID],
    store,
) -> OrderProgressPhoto:
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    count = (
        db.query(OrderProgressPhoto)
        .filter(OrderProgressPhoto.order_id == order_id)
        .count()
    )
    if count >= MAX_PER_ORDER:
        raise HTTPException(
            status_code=409, detail=f"Up to {MAX_PER_ORDER} progress photos per order"
        )
    clean_stage = _clean_stage(stage)
    clean_note = _clean_note(note)
    jpeg = _as_jpeg(content_type, data)
    photo_id = uuid.uuid4()
    key = _key(order_id, photo_id)
    media_service.save_private(key, jpeg, "image/jpeg", store)
    row = OrderProgressPhoto(
        id=photo_id,
        order_id=order_id,
        stage=clean_stage,
        note=clean_note,
        storage_key=key,
        uploaded_by=user_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def read_image_for_staff(db: Session, order_id: UUID, photo_id: UUID, store) -> bytes:
    row = (
        db.query(OrderProgressPhoto)
        .filter(
            OrderProgressPhoto.id == photo_id,
            OrderProgressPhoto.order_id == order_id,
        )
        .first()
    )
    if row:
        try:
            return media_service.read_private(row.storage_key, MAX_BYTES, store=store)
        except KeyError:
            pass
    raise HTTPException(status_code=404, detail="Progress photo not found")


def read_image_for_customer(
    db: Session, order_number: str, phone: str, photo_id: UUID, store
) -> bytes:
    order = public_service.find_order(db, order_number, phone)
    return read_image_for_staff(db, order.id, photo_id, store)


def delete(db: Session, order_id: UUID, photo_id: UUID, store) -> None:
    row = (
        db.query(OrderProgressPhoto)
        .filter(
            OrderProgressPhoto.id == photo_id,
            OrderProgressPhoto.order_id == order_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Progress photo not found")
    key = row.storage_key
    db.delete(row)
    db.commit()
    media_service.delete_private(key, store=store)
