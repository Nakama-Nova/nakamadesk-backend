"""Reads the place and time that GPS camera apps print on a picture.

The words are read by Tesseract (a program in the server image; without it nothing is read
and the place can be typed instead), then searched for coordinates. Reading print off a
photograph can go wrong, so what is found is marked "read from the stamp" and can be corrected.
"""

import io
import logging
import re
import shutil
import subprocess
from datetime import datetime
from decimal import Decimal
from typing import Optional, Tuple

from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

_NUM = r"(-?\d{1,3}\s?[.,]\s?\d{3,8})"
_LABELLED = re.compile(
    r"lat(?:itude)?\s*[:=\-]?\s*" + _NUM + r"[^\d\-]{0,25}?"
    r"(?:lon|lng|long|longitude)(?:g|gitude|itude)?\s*[:=\-]?\s*" + _NUM,
    re.IGNORECASE | re.DOTALL,
)
_PAIR = re.compile(
    r"(-?\d{1,2}\.\d{4,8})\s*\xb0?\s*([NS])?\s*[,;/ ]\s*(-?\d{1,3}\.\d{4,8})\s*\xb0?\s*([EW])?",
    re.IGNORECASE,
)
_DMS = re.compile(
    r"(\d{1,3})\s*\xb0\s*(\d{1,2})\s*['′]\s*(\d{1,2}(?:\.\d+)?)\s*[\"″]?\s*([NSEW])",
    re.IGNORECASE,
)
_DATE = re.compile(
    r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})\b(?:\D{0,6}?(\d{1,2}):(\d{2})\s*([AP]\.?M\.?)?)?",
    re.IGNORECASE,
)


def _place(lat, lon) -> Tuple[Optional[Decimal], Optional[Decimal]]:
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None, None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None, None
    return Decimal(f"{lat:.6f}"), Decimal(f"{lon:.6f}")


def parse_place(text: str) -> Tuple[Optional[Decimal], Optional[Decimal]]:
    """(latitude, longitude) found in the words, or (None, None)."""
    text = text or ""
    clean = lambda v: v.replace(" ", "").replace(",", ".")  # noqa: E731
    found = _LABELLED.search(text)
    if found:
        return _place(clean(found.group(1)), clean(found.group(2)))
    dms = {}
    for d, m, s, side in _DMS.findall(text):
        value = int(d) + int(m) / 60 + float(s) / 3600
        side = side.upper()
        dms["lat" if side in "NS" else "lon"] = -value if side in "SW" else value
    if len(dms) == 2:
        return _place(dms["lat"], dms["lon"])
    found = _PAIR.search(text)
    if found:
        lat, ns, lon, ew = found.groups()
        lat, lon = float(lat), float(lon)
        if (ns or "").upper() == "S":
            lat = -abs(lat)
        if (ew or "").upper() == "W":
            lon = -abs(lon)
        return _place(lat, lon)
    return None, None


def parse_taken(text: str) -> Optional[datetime]:
    """The day (and time) stamped, read as day/month/year as written in India."""
    for d, m, y, hh, mm, half in _DATE.findall(text or ""):
        year = int(y) + (2000 if len(y) == 2 else 0)
        hour, minute = int(hh or 0), int(mm or 0)
        if half:
            hour = hour % 12 + (12 if half.upper().startswith("P") else 0)
        try:
            when = datetime(year, int(m), int(d), hour, minute)
        except ValueError:
            continue
        if 2000 <= when.year <= 2100:
            return when
    return None


def parse_address(text: str) -> Optional[str]:
    """The address lines printed above the coordinates (GPS Map Camera prints the town, then
    the street with the PIN code). None when nothing that looks like an Indian address is there.
    """
    lines = [" ".join(x.split()) for x in (text or "").splitlines() if x.strip()]
    at = next(
        (i for i, x in enumerate(lines) if re.match(r".{0,4}lat", x, re.IGNORECASE)),
        None,
    )
    if not at:
        return None
    for count in (2, 3, 1):
        block = ", ".join(lines[max(0, at - count) : at])
        if re.search(r"\b\d{6}\b", block):
            break
    else:
        return None
    block = re.sub(
        r"^.*?\b[0-9A-Za-z]{4}\+[0-9A-Za-z]{2,3},?\s*", "", block
    )  # the plus code
    block = re.sub(r"[^\w,./&()' -]", "", block)
    block = re.sub(r"\s*,(\s*,)+", ",", block).strip(" ,.-")
    return block[:300] if len(block) > 8 else None


# where to look, as (from the left, from the top) fractions: the dark box beside the little
# map (GPS Map Camera and most like it), then the bottom band, then everything
_REGIONS = ((0.30, 0.76), (0.0, 0.55), (0.0, 0.0))


def _variants(data: bytes):
    """The part of the picture where stamps sit, prepared a few ways for reading."""
    with Image.open(io.BytesIO(data)) as img:
        img = ImageOps.exif_transpose(img).convert("L")
    for left, top in _REGIONS:
        part = img.crop(
            (int(img.width * left), int(img.height * top), img.width, img.height)
        )
        scale = 2000 / part.width
        part = part.resize(
            (2000, max(1, int(part.height * scale))), Image.Resampling.LANCZOS
        )
        yield part.point(lambda v: 0 if v > 175 else 255)  # light print on a dark box
        yield part


def _words(image: Image.Image) -> str:
    out = io.BytesIO()
    image.save(out, "PNG")
    done = subprocess.run(
        ["tesseract", "stdin", "stdout", "--psm", "6"],
        input=out.getvalue(),
        capture_output=True,
        timeout=20,
        check=False,
    )
    return done.stdout.decode("utf-8", "replace")


def available() -> bool:
    return shutil.which("tesseract") is not None


def read_printed(data: bytes):
    """(latitude, longitude, taken, address) as printed on the picture; None for what is not
    found. Never raises: a picture that cannot be read is still kept."""
    lat = lon = taken = address = None
    if not available():
        return lat, lon, taken, address
    try:
        for image in _variants(data):
            text = _words(image)
            taken = taken or parse_taken(text)
            lat, lon = parse_place(text)
            address = address or parse_address(text)
            if lat is not None:
                break
    except Exception:  # noqa: BLE001  reading is a help, never a condition
        logger.warning("A picture's printed stamp could not be read", exc_info=True)
    return lat, lon, taken, address
