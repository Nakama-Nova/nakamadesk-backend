"""
Product photo / 3D model storage.

Files live under settings.MEDIA_DIR and are served at /media/<storage_key>.
Only this module knows that, so moving to R2/S3 later means changing save(),
delete() and url() here and nothing else.
"""

import io
import os
import re
import uuid
from pathlib import Path
from typing import Tuple

from fastapi import HTTPException
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import settings

# content type -> (kind, file extension)
ALLOWED = {
    "image/jpeg": ("image", "jpg"),
    "image/png": ("image", "png"),
    "image/webp": ("image", "webp"),
    "model/gltf-binary": ("glb", "glb"),
}
MAX_BYTES = {"image": 10 * 1024 * 1024, "glb": 25 * 1024 * 1024}
_PIL_FORMAT = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}


# Website photos: shown at most about 1100 px wide (a retina phone or a big desk screen), so 2000 px on the
# long side is plenty. Staff often upload camera or render files of several MB; those are shrunk on the way in.
WEB_MAX_SIDE = 2000
WEB_QUALITY = 82
LEAVE_ALONE_BYTES = (
    300 * 1024
)  # a file this small and not oversized is kept exactly as uploaded


def optimise_image(ext: str, data: bytes) -> Tuple[str, bytes, str]:
    """
    Make an uploaded photo web-sized. Returns (extension, bytes, content type).

    Larger than WEB_MAX_SIDE on the long side, or bigger than LEAVE_ALONE_BYTES, becomes a WebP (quality
    WEB_QUALITY) scaled to fit WEB_MAX_SIDE, turned upright by its EXIF orientation, with EXIF (including GPS
    location) dropped. Small photos, animated images and anything we cannot re-encode are returned unchanged, as is
    any result that would not be smaller. Never raises: a photo that cannot be optimised is stored as it came.
    """
    original = (ext, data, _CONTENT_TYPES[ext])
    try:
        with Image.open(io.BytesIO(data)) as img:
            if getattr(img, "n_frames", 1) > 1:  # animated: leave it
                return original
            width, height = img.size
            oversized = max(width, height) > WEB_MAX_SIDE
            if not oversized and len(data) <= LEAVE_ALONE_BYTES:
                return original
            img = ImageOps.exif_transpose(img)
            img.thumbnail((WEB_MAX_SIDE, WEB_MAX_SIDE), Image.Resampling.LANCZOS)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
            out = io.BytesIO()
            img.save(out, "WEBP", quality=WEB_QUALITY, method=4)
    except Exception:  # noqa: BLE001
        return original
    result = out.getvalue()
    if len(result) >= len(data) and not oversized:
        return original
    return "webp", result, "image/webp"


def max_read_size(content_type: str = "") -> int:
    """Most bytes worth reading from an upload before it is surely too big for its type."""
    if content_type in ALLOWED:
        return MAX_BYTES[ALLOWED[content_type][0]] + 1
    return max(MAX_BYTES.values()) + 1


def _is_glb(data: bytes) -> bool:
    """The 12-byte GLB header: magic, version, and a length that matches the file."""
    return (
        len(data) >= 12
        and data[:4] == b"glTF"
        and int.from_bytes(data[4:8], "little") in (1, 2)
        and int.from_bytes(data[8:12], "little") == len(data)
    )


def validate(content_type: str, data: bytes) -> Tuple[str, str]:
    """
    Check an upload and return (kind, extension). The declared content type is
    not trusted: images must really decode as that format and a .glb must have a
    whole glTF header.
    """
    if content_type not in ALLOWED:
        raise HTTPException(
            status_code=415, detail="Only JPG, PNG, WebP images or .glb models"
        )
    kind, ext = ALLOWED[content_type]
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(data) > MAX_BYTES[kind]:
        raise HTTPException(
            status_code=413,
            detail=f"File too large (max {MAX_BYTES[kind] // (1024 * 1024)} MB)",
        )
    if kind == "image":
        try:
            with Image.open(io.BytesIO(data)) as img:
                fmt = img.format
                img.verify()
        except (
            UnidentifiedImageError,
            Image.DecompressionBombError,
            OSError,
            ValueError,
        ):
            raise HTTPException(status_code=400, detail="Not a valid image") from None
        if fmt != _PIL_FORMAT[ext]:
            raise HTTPException(
                status_code=400, detail="File content does not match its type"
            )
    elif not _is_glb(data):
        raise HTTPException(status_code=400, detail="Not a valid .glb file")
    return kind, ext


# Where a public file (the shop's photos and 3D models) lives, product_assets.storage:
#   "public"  the object store, under public/..., served by /media (what production uses:
#             a serverless disk is wiped between requests, so files cannot live there)
#   "local"   this server's own disk (development and tests, where there is no store)
# Both are shown on the website; "s3" files stay private and are never listed publicly.
PUBLIC_PREFIX = "public/"
MEDIA_STORAGES = ("local", "public")
_CONTENT_TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "glb": "model/gltf-binary",
}


def _local_path(storage_key: str) -> Path:
    """The file for a storage key on this server's disk, refusing anything outside MEDIA_DIR."""
    base = os.path.realpath(settings.MEDIA_DIR)
    full = os.path.realpath(os.path.join(base, storage_key))
    if not full.startswith(base + os.sep):
        raise ValueError("path is outside the media folder")
    return Path(full)


def save(item_id: uuid.UUID, ext: str, data: bytes) -> str:
    """Write the file to this server's disk and return its storage_key (relative path)."""
    key = f"items/{item_id}/{uuid.uuid4().hex}.{ext}"
    path = _local_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return key


def save_public(
    item_id: uuid.UUID, ext: str, data: bytes, store=None
) -> Tuple[str, str]:
    """
    Keep a public file and return (storage_key, storage). With an object store it goes
    there; without one (development, tests) it goes to this server's disk.
    """
    if store is None:
        return save(item_id, ext, data), "local"
    key = f"{PUBLIC_PREFIX}items/{item_id}/{uuid.uuid4().hex}.{ext}"
    store.put_bytes(key, data, _CONTENT_TYPES.get(ext, "application/octet-stream"))
    return key, "public"


def delete(storage_key: str, storage: str = "local", store=None) -> None:
    """Remove a public file. Never fails the request: a stray file is harmless."""
    try:
        if storage == "public":
            if store is not None:
                store.delete(storage_key)
        else:
            _local_path(storage_key).unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


# Staff-only pictures that the API itself serves (design pictures). They sit under
# private/ in the object store, or on this server's disk when there is no store;
# /media refuses this prefix, so they can never be fetched by URL.
PRIVATE_PREFIX = "private/"


def save_private(key: str, data: bytes, content_type: str, store=None) -> None:
    """Keep a staff-only file under `key` (must start with private/)."""
    assert key.startswith(PRIVATE_PREFIX)
    if store is not None:
        store.put_bytes(key, data, content_type)
        return
    path = _local_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def read_private(key: str, max_bytes: int, store=None) -> bytes:
    """The bytes of a private file. Raises KeyError if it is gone."""
    assert key.startswith(PRIVATE_PREFIX)
    if store is not None:
        return store.get_bytes(key, max_bytes)
    try:
        return _local_path(key).read_bytes()
    except (FileNotFoundError, ValueError):
        raise KeyError(key) from None


def delete_private(key: str, store=None) -> None:
    """Remove a private file. Never fails the request: a stray file is harmless."""
    try:
        if store is not None:
            store.delete(key)
        else:
            _local_path(key).unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def url(storage_key: str) -> str:
    return f"/media/{storage_key}"


# ---------------------------------------------------------------------------
# Files that go to the private object store (presigned upload, not via the API)
# ---------------------------------------------------------------------------
MB = 1024 * 1024

# kind -> (allowed extensions, max bytes, may be shown on the website?)
PRIVATE_KINDS = {
    "image": ({".jpg", ".jpeg", ".png", ".webp"}, 10 * MB, True),
    "render": ({".jpg", ".jpeg", ".png", ".webp"}, 15 * MB, True),
    "glb": ({".glb"}, 100 * MB, True),
    "part_model": ({".glb"}, 50 * MB, False),
    "stl": ({".stl"}, 300 * MB, False),
    "obj": ({".obj"}, 300 * MB, False),
    "ply": ({".ply"}, 300 * MB, False),
    "nc": ({".nc", ".gcode", ".ngc", ".tap"}, 50 * MB, False),
    # the stored master of a flat carving (16-bit grey, white = nearest): every other file is made from it on request
    "depth": ({".png"}, 50 * MB, False),
    # the CAD folder asked for later: a zip of the model, the outline (DXF, SVG), the depth map and a read-me
    "cad": ({".zip"}, 300 * MB, False),
    "source_scan": (
        {".mp4", ".mov", ".jpg", ".jpeg", ".png", ".zip"},
        1024 * MB,
        False,
    ),
}


# What is allowed on the PUBLIC disk (what validate() above checks and limits).
def publishable_max(kind: str) -> int:
    return MAX_BYTES["glb" if kind == "glb" else "image"]


_CONTENT_TYPE = re.compile(r"^[a-z]+/[a-z0-9][a-z0-9.+-]*\Z")


def validate_private_upload(kind: str, filename: str, content_type: str, size: int):
    """Check a presign request. Returns the lower-case extension."""
    if kind not in PRIVATE_KINDS:
        raise HTTPException(status_code=400, detail=f"Unknown file kind '{kind}'")
    exts, max_bytes, _ = PRIVATE_KINDS[kind]
    ext = Path(filename or "").suffix.lower()
    if ext not in exts:
        raise HTTPException(
            status_code=415,
            detail=f"{kind} files must end in {', '.join(sorted(exts))}",
        )
    if not _CONTENT_TYPE.match(content_type or ""):
        raise HTTPException(status_code=400, detail="Invalid content type")
    if size < 1 or size > max_bytes:
        raise HTTPException(
            status_code=413, detail=f"File must be 1 byte to {max_bytes // MB} MB"
        )
    return ext


def private_key(item_id: uuid.UUID, kind: str, ext: str) -> str:
    return f"items/{item_id}/{kind}/{uuid.uuid4().hex}{ext}"


def can_be_public(kind: str) -> bool:
    return kind in PRIVATE_KINDS and PRIVATE_KINDS[kind][2]
