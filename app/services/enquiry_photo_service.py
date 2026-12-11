"""
Pictures a shopper attaches to a custom-order request: a sketch, or a photo of
what they have in mind. Staff-only: kept private and never served by /media.
The order's custom_specs["photos"] says how many there are.
"""

import io

from fastapi import HTTPException
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from app.models.order import Order
from app.services import media_service, public_service

MOST = 3
MAX_BYTES = media_service.MAX_BYTES["image"]


def _key(order: Order, number: int) -> str:
    return f"{media_service.PRIVATE_PREFIX}enquiries/{order.id}/{number}.jpg"


def _as_jpeg(content_type: str, data: bytes) -> bytes:
    """A fresh, upright, web-sized JPEG: nothing of the original file is kept, so no
    hidden location data and nothing that only pretends to be a picture."""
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


def add(
    db: Session, order_number: str, phone: str, content_type: str, data: bytes, store
) -> int:
    """Attach one picture and return how many the request now has. The order number
    and phone must match, as for tracking."""
    found = public_service.find_order(db, order_number, phone)
    jpeg = _as_jpeg(content_type, data)
    order = (
        db.query(Order)
        .filter(Order.id == found.id)
        .with_for_update()
        .populate_existing()
        .one()
    )
    if order.order_type != "custom" or order.status != "draft":
        raise HTTPException(
            status_code=409, detail="Pictures can only be added to a new request"
        )
    specs = dict(order.custom_specs or {})
    have = int(specs.get("photos") or 0)
    if have >= MOST:
        raise HTTPException(status_code=409, detail=f"Up to {MOST} pictures")
    media_service.save_private(_key(order, have + 1), jpeg, "image/jpeg", store)
    specs["photos"] = have + 1
    order.custom_specs = specs
    db.commit()
    return have + 1


def read(db: Session, order_id, number: int, store) -> bytes:
    order = db.get(Order, order_id)
    if order and 1 <= number <= MOST:
        try:
            return media_service.read_private(
                _key(order, number), MAX_BYTES, store=store
            )
        except KeyError:
            pass
    raise HTTPException(status_code=404, detail="Picture not found")
