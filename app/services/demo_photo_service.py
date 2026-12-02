"""Pictures of demolition sites, such as those from a GPS map camera app.

The place and time come from the picture file when it carries them, else from the stamp the
camera app printed on the picture (stamp_reader), else they can be typed. The pictures are
private: only the API serves them.
"""

import hashlib
import io
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from PIL import Image
from sqlalchemy.orm import Session

from app.models.demolition import DemoBuilding, DemoPhoto
from app.services import media_service, stamp_reader

STAGES = ("before", "during", "after", "item", "paper")
MOST_PER_BUILDING = 500
_GPS_IFD, _EXIF_IFD = 0x8825, 0x8769
_TAKEN = 0x9003  # DateTimeOriginal


def _degrees(parts, ref, limit) -> Optional[Decimal]:
    try:
        d, m, s = (float(x) for x in parts)
        value = d + m / 60 + s / 3600
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if str(ref).upper() in ("S", "W"):
        value = -value
    if not -limit <= value <= limit:  # also refuses "nan"
        return None
    return Decimal(f"{value:.6f}")


def read_stamp(data: bytes):
    """(latitude, longitude, taken at) from the file's own tags; None for what it lacks."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            exif = img.getexif()
            gps = exif.get_ifd(_GPS_IFD)
            more = exif.get_ifd(_EXIF_IFD)
    except Exception:  # noqa: BLE001  unreadable tags are simply absent
        return None, None, None
    lat = _degrees(gps.get(2) or (), gps.get(1), 90)
    lon = _degrees(gps.get(4) or (), gps.get(3), 180)
    if lat is None or lon is None or (lat == 0 and lon == 0):
        lat = lon = None
    try:
        taken = datetime.strptime(str(more.get(_TAKEN)), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        taken = None
    return lat, lon, taken


def add(
    db: Session,
    building: DemoBuilding,
    data: bytes,
    content_type: str,
    stage: str,
    caption: Optional[str],
    user_id,
    store=None,
) -> DemoPhoto:
    kind, ext = media_service.validate(content_type, data)
    if kind != "image":
        raise HTTPException(status_code=415, detail="Send a JPG, PNG or WebP picture")
    if stage not in STAGES:
        raise HTTPException(status_code=422, detail="Unknown kind of picture")
    digest = hashlib.sha256(data).hexdigest()
    mine = db.query(DemoPhoto).filter(DemoPhoto.building_id == building.id)
    if mine.filter(DemoPhoto.digest == digest).first():
        raise HTTPException(
            status_code=409, detail="This picture is already on this building"
        )
    if mine.count() >= MOST_PER_BUILDING:
        raise HTTPException(
            status_code=409, detail="This building has too many pictures"
        )
    lat, lon, taken = read_stamp(data)  # before resizing, which drops the tags
    source = "file" if lat is not None else None
    address = None
    if lat is None:  # most GPS camera apps print it on the picture instead
        lat, lon, printed, address = stamp_reader.read_printed(data)
        source = "stamp" if lat is not None else None
        taken = taken or printed
    ext, kept, content_type = media_service.optimise_image(ext, data)
    key = f"{media_service.PRIVATE_PREFIX}demolition/{building.id}/{uuid.uuid4().hex}.{ext}"
    media_service.save_private(key, kept, content_type, store)
    row = DemoPhoto(
        building_id=building.id,
        stage=stage,
        caption=(caption or "").strip()[:200] or None,
        storage_key=key,
        content_type=content_type,
        size=len(kept),
        digest=digest,
        taken_at=taken,
        latitude=lat,
        longitude=lon,
        place_from=source,
        created_by=user_id,
    )
    db.add(row)
    if lat is not None and building.latitude is None:  # the first picture places it
        building.latitude, building.longitude = lat, lon
    if address and not building.address:  # never over what somebody typed
        building.address = address
    db.commit()
    db.refresh(row)
    return row


def set_place(db: Session, row: DemoPhoto, text: str) -> DemoPhoto:
    """The place typed or pasted from the stamp. It also corrects the building's map point
    when that came from this picture."""
    lat, lon = stamp_reader.parse_place(text)
    if lat is None:
        raise HTTPException(
            status_code=422,
            detail="Type it as printed, for example: Lat 13.440123 Long 79.550456",
        )
    building = db.get(DemoBuilding, row.building_id)
    if building.latitude is None or (building.latitude, building.longitude) == (
        row.latitude,
        row.longitude,
    ):
        building.latitude, building.longitude = lat, lon
    row.latitude, row.longitude, row.place_from = lat, lon, "typed"
    db.commit()
    db.refresh(row)
    return row


def read(row: DemoPhoto, store=None) -> bytes:
    try:
        return media_service.read_private(
            row.storage_key, media_service.MAX_BYTES["image"], store
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="Picture not found") from None


def remove(db: Session, row: DemoPhoto, store=None) -> None:
    key = row.storage_key
    db.delete(row)
    db.commit()
    media_service.delete_private(key, store)
