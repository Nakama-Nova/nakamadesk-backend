"""
The 3D Lab (staff only): parts of a furniture piece, solved for a size.

Everyone in the workshop (owner, manager, achari, worker) can VIEW. Only the
owner and managers can change part definitions. Viewing never changes data:
picking Small/Medium/Large or typing a custom size just recalculates.
"""

import io
import json
import re
import uuid as uuidlib
from pathlib import Path
from typing import Dict, List, Optional
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, RedirectResponse
from PIL import Image, ImageOps
from sqlalchemy import func

from app.api.scans import GCODE_NEEDS_WIDTH, Crop
from app.core.security import create_scoped_token, verify_token
from app.db.deps import (
    LAB_COOKIE,
    check_token_version,
    get_lab_editor,
    get_lab_user,
    get_uow,
)
from app.iam import service as iam
from app.models.category import Category
from app.models.design import Design
from app.models.furniture_carving import FurnitureCarving
from app.models.furniture_hardware import FurnitureHardware
from app.models.furniture_part import FurniturePart
from app.models.item import Item
from app.models.product_asset import ProductAsset
from app.models.raw_material import RawMaterial
from app.models.scan_job import ScanJob
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.lab import (
    CarvingListIn,
    CarvingOut,
    CopyPartsIn,
    DesignFromScanIn,
    Face,
    FurnitureIn,
    HardwareListIn,
    HardwareOut,
    LabItem,
    LinkIn,
    MakeFilesIn,
    PartOut,
    PartsIn,
    PresetsIn,
    SizeIn,
    TemplateApplyIn,
)
from app.services import (
    crop_service,
    design_service,
    lab_service,
    lab_templates,
    media_service,
)
from app.services.object_store import S3Store, get_store_or_none
from app.utils.paging import Page

RESTORE = "restoration:project:access"  # owner and artisans, by default

router = APIRouter(prefix="/lab", tags=["3D Lab"])
STATIC_DIR = Path(__file__).resolve().parent.parent / "static" / "lab"
LINK_MINUTES, SESSION_MINUTES = 10, 30

PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    # own scripts/styles only; data from this server; models may come from the store
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "connect-src 'self' https:; frame-ancestors 'none'"
    ),
}


# ------------------------------------------------------------------ helpers
def _item(uow: AbstractUnitOfWork, item_id: UUID) -> Item:
    item = uow.items.get_by_id(item_id)
    if not item or not item.is_active:
        raise HTTPException(status_code=404, detail="Item not found")
    return item


def _furniture(uow: AbstractUnitOfWork, item_id: UUID) -> Item:
    item = _item(uow, item_id)
    if not item.is_furniture:
        raise HTTPException(
            status_code=404, detail="This item is not set up as furniture"
        )
    return item


def _parts(uow: AbstractUnitOfWork, item_id: UUID) -> List[FurniturePart]:
    return (
        uow.session.query(FurniturePart)
        .filter(FurniturePart.item_id == item_id)
        .order_by(FurniturePart.assembly_step, FurniturePart.sort)
        .all()
    )


def _hardware(uow: AbstractUnitOfWork, item_id: UUID) -> List[FurnitureHardware]:
    return (
        uow.session.query(FurnitureHardware)
        .filter(FurnitureHardware.item_id == item_id)
        .order_by(FurnitureHardware.sort)
        .all()
    )


def _carvings(uow: AbstractUnitOfWork, item_id: UUID) -> List[FurnitureCarving]:
    return (
        uow.session.query(FurnitureCarving)
        .filter(FurnitureCarving.item_id == item_id)
        .order_by(FurnitureCarving.sort)
        .all()
    )


def _designs(uow: AbstractUnitOfWork, ids) -> Dict[UUID, Design]:
    ids = list(ids)
    if not ids:
        return {}
    return {d.id: d for d in uow.session.query(Design).filter(Design.id.in_(ids)).all()}


def _design_scans(uow: AbstractUnitOfWork, item_id: UUID) -> list:
    """
    Flat-carving scans of this item, newest first: finished ones that have a depth
    picture, and marked areas still waiting for (or on) the workshop PC, or failed.
    """
    scans = (
        uow.session.query(ScanJob)
        .filter(
            ScanJob.item_id == item_id,
            ScanJob.status.in_(("uploaded", "processing", "failed", "done")),
            ScanJob.params["shape"].astext == "relief",
        )
        .order_by(ScanJob.created_at.desc())
        .limit(20)
        .all()
    )
    ids = [s.id for s in scans]
    if not ids:
        return []
    with_picture = {
        r[0]
        for r in uow.session.query(ProductAsset.scan_id)
        .filter(ProductAsset.scan_id.in_(ids), ProductAsset.kind == "render")
        .all()
    }
    made = {
        d.scan_id: d
        for d in uow.session.query(Design).filter(Design.scan_id.in_(ids)).all()
    }
    exports = (
        uow.session.query(ScanJob)
        .filter(
            ScanJob.item_id == item_id,
            ScanJob.params["shape"].astext == "export",
            ScanJob.params["from_scan"].astext.in_([str(i) for i in ids]),
        )
        .order_by(ScanJob.created_at.desc())
        .all()
    )
    files: dict = {}
    for a in (
        uow.session.query(ProductAsset)
        .filter(ProductAsset.scan_id.in_(ids + [e.id for e in exports]))
        .order_by(ProductAsset.sort, ProductAsset.created_at)
        .all()
    ):
        files.setdefault(a.scan_id, []).append(
            {
                "id": str(a.id),
                "kind": a.kind,
                "bytes": a.bytes,
                "alt": a.alt,
                "download_path": f"/lab/assets/{a.id}/download",
            }
        )
    asked: dict = {}
    for e in exports:
        asked.setdefault(e.params["from_scan"], []).append(
            {
                "id": str(e.id),
                "status": e.status,
                "progress": e.progress,
                "error": e.error,
                "outputs": e.params.get("outputs", []),
                "real_width_mm": e.params.get("real_width_mm"),
                "created_at": e.created_at.isoformat() if e.created_at else None,
                "files": files.get(e.id, []),
            }
        )
    return [
        {
            "id": str(s.id),
            "status": s.status,
            "progress": s.progress,
            "note": s.note,
            "error": s.error,
            "label": (s.params or {}).get("label"),
            "area": bool(
                (s.params or {}).get("crop")
            ),  # a marked area, not a whole photo
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "real_width_mm": (s.params or {}).get("real_width_mm"),
            "gcode": bool((s.params or {}).get("gcode")),
            "files": files.get(
                s.id, []
            ),  # what this scan keeps (the depth map is the master)
            "can_make_files": any(f["kind"] == "depth" for f in files.get(s.id, [])),
            "exports": asked.get(
                str(s.id), []
            ),  # files asked for later, made from the depth map
            "design": (
                {
                    "id": str(made[s.id].id),
                    "sku": made[s.id].sku,
                    "name": made[s.id].name,
                }
                if s.id in made
                else None
            ),
        }
        for s in scans
        if s.status != "done" or s.id in with_picture
    ]


def _install(
    uow: AbstractUnitOfWork,
    item: Item,
    parts: List[FurniturePart],
    hardware: List[FurnitureHardware],
    carvings: List[FurnitureCarving],
    replace: bool,
) -> dict:
    """
    Give a piece this new set of parts (and hardware and carvings), replacing what it has. Refused
    unless `replace` when it already has something, and unless every formula works for the
    piece's own sizes (the 422 names the part and the size, as for any save).
    """
    have = (
        len(_parts(uow, item.id)),
        len(_hardware(uow, item.id)),
        len(_carvings(uow, item.id)),
    )
    if any(have) and not replace:
        raise HTTPException(
            status_code=409,
            detail=f"{item.name} already has {have[0]} parts, {have[1]} hardware lines and "
            f"{have[2]} carvings. Choose to replace them to start over",
        )
    lab_service.check_definition(item, parts)
    lab_service.check_hardware(item, hardware, parts)
    designs = _designs(uow, {c.design_id for c in carvings})
    lab_service.check_carvings(item, carvings, parts, designs)
    with uow:
        for model in (FurnitureCarving, FurnitureHardware, FurniturePart):
            uow.session.query(model).filter(model.item_id == item.id).delete()
        uow.session.add_all(parts)
        uow.session.flush()  # the parts first: hardware and carvings point at them
        uow.session.add_all(hardware + carvings)
        uow.commit()
    uow.session.expire_all()
    return _solved(uow, item)


def _check_all(uow: AbstractUnitOfWork, item: Item) -> None:
    """After a size change: parts, hardware AND carving margins must still work at every size."""
    parts = _parts(uow, item.id)
    lab_service.check_definition(item, parts)
    lab_service.check_hardware(item, _hardware(uow, item.id), parts)
    carvings = _carvings(uow, item.id)
    designs = _designs(uow, {c.design_id for c in carvings})
    lab_service.check_carvings(item, carvings, parts, designs)


def _solved(uow: AbstractUnitOfWork, item: Item, **size) -> dict:
    carvings = _carvings(uow, item.id)
    return lab_service.solve(
        item,
        _parts(uow, item.id),
        hardware=_hardware(uow, item.id),
        carvings=carvings,
        designs=_designs(uow, {c.design_id for c in carvings}),
        **size,
    )


# ------------------------------------------------------------------ read (everyone in the workshop)
@router.get("/items", response_model=List[LabItem])
def list_furniture(
    page: Page = Depends(),
    user: User = Depends(get_lab_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    counts = dict(
        uow.session.query(FurniturePart.item_id, func.count(FurniturePart.id))
        .group_by(FurniturePart.item_id)
        .all()
    )
    query = (
        uow.session.query(Item)
        .filter(Item.is_furniture.is_(True), Item.is_active.is_(True))
        .order_by(Item.name, Item.id)
    )
    items = page.apply(query).all()
    return [
        LabItem(
            id=i.id,
            name=i.name,
            sku=i.sku,
            parts=counts.get(i.id, 0),
            sizes=list(lab_service.presets(i)),
        )
        for i in items
    ]


@router.get("/items/{item_id}")
def solve_item(
    item_id: UUID,
    size: Optional[str] = Query(None, pattern="^[SMLsml]$", description="S, M or L"),
    l: Optional[float] = Query(None, description="custom length, mm"),  # noqa: E741
    w: Optional[float] = Query(None, description="custom width, mm"),
    h: Optional[float] = Query(None, description="custom height, mm"),
    user: User = Depends(get_lab_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The parts, positions and cutting list for a size. Read-only: nothing is saved."""
    item = _furniture(uow, item_id)
    out = _solved(uow, item, size=size, l=l, w=w, h=h)
    out["can_edit"] = iam.allowed(
        uow.session, user, "lab:part:edit"
    )  # the viewer then offers an Edit button
    return out


@router.get("/designs/{design_id}/image")
def design_image(
    design_id: UUID,
    user: User = Depends(get_lab_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """
    The picture of a design that is carved on some furniture, for the viewer. Only
    designs placed in the Lab are served here; the rest of the library stays
    owner and artisan only.
    """
    carved = (
        uow.session.query(FurnitureCarving.id)
        .filter(FurnitureCarving.design_id == design_id)
        .first()
    )
    design = uow.session.get(Design, design_id) if carved else None
    return design_service.image_response(design, store)


@router.get("/parts/{part_id}/model")
def part_model(
    part_id: UUID,
    user: User = Depends(get_lab_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """Signed link to a carved part's .glb (the viewer loads it)."""
    part = uow.session.query(FurniturePart).filter(FurniturePart.id == part_id).first()
    asset = (
        uow.session.query(ProductAsset)
        .filter(ProductAsset.id == part.model_asset_id)
        .first()
        if part and part.model_asset_id
        else None
    )
    if not asset:
        raise HTTPException(status_code=404, detail="No model for this part")
    if asset.storage in media_service.MEDIA_STORAGES:
        return RedirectResponse(f"/media/{asset.storage_key}")
    if store is None:
        raise HTTPException(status_code=503, detail="File storage is not set up yet")
    return RedirectResponse(store.presign_get(asset.storage_key, filename="part.glb"))


# ------------------------------------------------------------------ edit (owner, manager)
@router.get("/items/{item_id}/definition")
def get_definition(
    item_id: UUID,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The raw formulas, for the editor page."""
    item = _item(uow, item_id)
    category = uow.session.get(Category, item.category_id) if item.category_id else None
    return {
        "item": {
            "id": str(item.id),
            "name": item.name,
            "is_furniture": item.is_furniture,
        },
        # the shop's category of this product and the template that fits it (or None)
        "category": category.name if category else None,
        "suggestion": lab_templates.suggestion(category.name if category else None),
        "dimensions_mm": item.dimensions_mm,
        "presets": lab_service.presets(item),
        "parts": [
            PartOut.model_validate(p).model_dump(mode="json")
            for p in _parts(uow, item_id)
        ],
        # every line, clamps included (kind "clamp"): this is what PUT .../hardware replaces
        "hardware": [
            HardwareOut.model_validate(h).model_dump(mode="json")
            for h in _hardware(uow, item_id)
        ],
        "carvings": [
            CarvingOut.model_validate(c).model_dump(mode="json")
            for c in _carvings(uow, item_id)
        ],
        # finished flat-carving scans of this piece, and the design each already became
        "scans": _design_scans(uow, item_id),
        # the CNC designs an editor may carve (code and name only; designs stay owner/artisan)
        "designs": [
            {
                "id": str(d.id),
                "sku": d.sku,
                "name": d.name,
                "category": d.category,
                "has_image": bool(d.image_key),
            }
            for d in uow.session.query(Design)
            .filter(Design.status != "retired")
            .order_by(Design.sku)
            .all()
        ],
    }


@router.put("/items/{item_id}/parts")
def replace_parts(
    item_id: UUID,
    body: PartsIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Replace the whole part list. Rejected unless every formula works for every size."""
    item = _item(uow, item_id)
    new_parts = []
    kept = {p.id for p in _parts(uow, item_id)}
    seen = set()
    for n, p in enumerate(body.parts):
        if p.id and (p.id not in kept or p.id in seen):
            raise HTTPException(
                status_code=422, detail=f"{p.name}: id is not a part of this item"
            )
        if p.id:
            seen.add(p.id)
        if p.raw_material_id and not uow.session.get(RawMaterial, p.raw_material_id):
            raise HTTPException(
                status_code=422, detail=f"{p.name}: raw material not found"
            )
        if p.model_asset_id:
            asset = uow.session.get(ProductAsset, p.model_asset_id)
            if (
                not asset
                or asset.item_id != item_id
                or asset.kind not in ("part_model", "glb")
            ):
                raise HTTPException(
                    status_code=422,
                    detail=f"{p.name}: model must be a part_model file of this item",
                )
        new_parts.append(FurniturePart(item_id=item_id, sort=n, **p.model_dump()))
    lab_service.check_definition(
        item, new_parts
    )  # 422 with the part and size on failure
    with uow:
        # Hardware and carvings point at parts by id and the delete below sets those links to
        # NULL, so remember the ones whose part comes back (same id) and restore them.
        links = [
            (model, row.id, row.part_id)
            for model, rows in (
                (FurnitureHardware, _hardware(uow, item_id)),
                (FurnitureCarving, _carvings(uow, item_id)),
            )
            for row in rows
            if row.part_id in seen
        ]
        uow.session.query(FurniturePart).filter(
            FurniturePart.item_id == item_id
        ).delete()
        uow.session.add_all(new_parts)
        uow.session.flush()
        for model, row_id, part_id in links:
            uow.session.query(model).filter(model.id == row_id).update(
                {"part_id": part_id}
            )
        uow.commit()
    uow.session.expire_all()
    return _solved(uow, item)


@router.put("/items/{item_id}/hardware")
def replace_hardware(
    item_id: UUID,
    body: HardwareListIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Replace the whole hardware list (screws, nails, dowels, clamps...). Rejected
    unless every quantity formula gives 0 or more for every size.
    """
    item = _item(uow, item_id)
    parts = _parts(uow, item_id)
    part_ids = {p.id for p in parts}
    new_lines = []
    for n, h in enumerate(body.hardware):
        if h.part_id and h.part_id not in part_ids:
            raise HTTPException(
                status_code=422,
                detail=f"{item.name}: hardware line {n + 1} ({h.name}): part not found on this item",
            )
        new_lines.append(FurnitureHardware(item_id=item_id, sort=n, **h.model_dump()))
    lab_service.check_hardware(item, new_lines, parts)
    with uow:
        uow.session.query(FurnitureHardware).filter(
            FurnitureHardware.item_id == item_id
        ).delete()
        uow.session.add_all(new_lines)
        uow.commit()
    uow.session.expire_all()
    return _solved(uow, item)


@router.put("/items/{item_id}/carvings")
def replace_carvings(
    item_id: UUID,
    body: CarvingListIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Replace the whole list of carvings (a design on a part's face). A design is
    stored once in CNC designs and may be placed any number of times, for
    example on both side panels. A design placed here is filed under
    "furniture" in the designs library.
    """
    item = _item(uow, item_id)
    parts = _parts(uow, item_id)
    part_ids = {p.id for p in parts}
    designs = _designs(uow, {c.design_id for c in body.carvings})
    new_rows = []
    for n, c in enumerate(body.carvings, 1):
        if c.part_id not in part_ids:
            raise HTTPException(
                status_code=422,
                detail=f"{item.name}: carving line {n}: part not found on this item",
            )
        design = designs.get(c.design_id)
        if design is None:
            raise HTTPException(
                status_code=422,
                detail=f"{item.name}: carving line {n}: design not found",
            )
        if not design.image_key:
            raise HTTPException(
                status_code=422,
                detail=f"{item.name}: carving line {n}: {design.sku} ({design.name}) "
                "has no picture yet. Add its picture in CNC designs first",
            )
        new_rows.append(FurnitureCarving(item_id=item_id, sort=n - 1, **c.model_dump()))
    lab_service.check_carvings(item, new_rows, parts, designs)
    with uow:
        uow.session.query(FurnitureCarving).filter(
            FurnitureCarving.item_id == item_id
        ).delete()
        uow.session.add_all(new_rows)
        for d in designs.values():
            if d.category == "general":
                d.category = "furniture"
        uow.commit()
    uow.session.expire_all()
    return _solved(uow, item)


AREA_PHOTO_MAX = 25 * 1024 * 1024
AREA_PHOTO_TYPES = {"image/jpeg": ".jpg", "image/png": ".png"}  # what the worker reads


def _json_field(text: Optional[str], what: str):
    if text in (None, ""):
        return None
    try:
        return json.loads(text)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{what} is not valid") from None


@router.get("/items/{item_id}/scans")
def design_scans(
    item_id: UUID,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The editor refreshes this while a marked area waits for the workshop PC."""
    _item(uow, item_id)
    return _design_scans(uow, item_id)


@router.get("/items/{item_id}/area-size")
def get_area_size(
    item_id: UUID,
    parts: List[UUID] = Query(..., description="the parts the carved area covers"),
    face: Face = Query("right", description="the face the photo was taken of"),
    size: Optional[str] = Query(
        None,
        pattern="^[SMLsml]$",
        description="S, M or L; the standard size if left out",
    ),
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Real width and height of a carved area, from the piece's own sizes (nothing typed, nothing saved)."""
    item = _furniture(uow, item_id)
    solved = lab_service.solve(item, _parts(uow, item.id), size=size)
    return {
        "size": solved["size"],
        **lab_service.area_size(solved["parts"], {str(p) for p in parts}, face),
    }


async def _read_photo(photo: UploadFile):
    """The bytes and the on-screen size of an uploaded JPG or PNG, checked to really be one."""
    data = await photo.read(AREA_PHOTO_MAX + 1)
    if photo.content_type not in AREA_PHOTO_TYPES:
        raise HTTPException(status_code=415, detail="Send a JPG or PNG photo")
    if len(data) > AREA_PHOTO_MAX:
        raise HTTPException(status_code=413, detail="The photo is larger than 25 MB")
    media_service.validate(photo.content_type, data)  # really an image of that type
    with Image.open(io.BytesIO(data)) as img:
        return data, ImageOps.exif_transpose(img).size  # as it looks on screen


@router.post("/items/{item_id}/suggest-template", status_code=201)
async def suggest_template(
    item_id: UUID,
    photo: UploadFile = File(...),
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """
    Ask the workshop PC which built-in template a photo of the piece looks like. It answers
    with its best guesses (see GET .../suggestions); the photo is deleted once it has answered.
    """
    item = _item(uow, item_id)
    if item.item_type == "sculpture" and not iam.allowed(uow.session, user, RESTORE):
        raise HTTPException(
            status_code=403, detail="Sculpture scans are for the owner and artisans"
        )
    if store is None:
        raise HTTPException(status_code=503, detail="File storage is not set up yet")
    data, _ = await _read_photo(photo)
    job = ScanJob(
        item_id=item_id,
        artisan_only=item.item_type == "sculpture",
        created_by=user.id,
        source_kind="photos",
        status="created",
        params={"shape": "suggest", "choices": lab_templates.choices()},
    )
    uow.session.add(job)
    uow.session.flush()
    key = f"scans/{job.id}/src/{uuidlib.uuid4().hex}{AREA_PHOTO_TYPES[photo.content_type]}"
    store.put_bytes(key, data, photo.content_type)
    job.source_keys, job.source_bytes, job.status = [key], len(data), "uploaded"
    uow.commit()
    return {"id": str(job.id), "status": job.status}


@router.get("/items/{item_id}/suggestions")
def template_suggestions(
    item_id: UUID,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The latest template guesses for this piece: waiting, failed, or the best matches."""
    item = _item(uow, item_id)
    if item.item_type == "sculpture" and not iam.allowed(uow.session, user, RESTORE):
        raise HTTPException(
            status_code=403, detail="Sculpture scans are for the owner and artisans"
        )
    jobs = (
        uow.session.query(ScanJob)
        .filter(ScanJob.item_id == item_id, ScanJob.params["shape"].astext == "suggest")
        .order_by(ScanJob.created_at.desc())
        .limit(3)
        .all()
    )
    templates = lab_templates.all_templates()
    return [
        {
            "id": str(j.id),
            "status": j.status,
            "error": j.error,
            "created_at": j.created_at.isoformat() if j.created_at else None,
            "picks": [
                {
                    "template": p["id"],
                    "name": templates[p["id"]]["name"],
                    "score": p["score"],
                    "size_hint": templates[p["id"]]["size_hint"],
                }
                for p in (j.params or {}).get("picks", [])
                if p["id"]
                in templates  # a template removed since is simply not offered
            ],
        }
        for j in jobs
    ]


@router.post("/items/{item_id}/areas", status_code=201)
async def send_area(
    item_id: UUID,
    photo: UploadFile = File(...),
    quad: str = Form(
        ..., description="[[x,y] x4] top-left, top-right, bottom-right, bottom-left"
    ),
    outline: Optional[str] = Form(
        None, description="[[x,y], ...] cuts the design out of the area"
    ),
    label: Optional[str] = Form(None, max_length=80),
    real_width_mm: Optional[float] = Form(None, gt=0, le=5000),
    real_height_mm: Optional[float] = Form(None, gt=0, le=5000),
    gcode: bool = Form(False),
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """
    Mark one carved area on a photo of the piece and send it to the workshop PC. The
    worker straightens the area, reads its depth and finishes the job; the editor then
    offers it under "Designs from scans". A marked area is an ordinary flat-carving scan.
    """
    item = _item(uow, item_id)
    if item.item_type == "sculpture" and not iam.allowed(uow.session, user, RESTORE):
        raise HTTPException(
            status_code=403, detail="Sculpture scans are for the owner and artisans"
        )
    if gcode and not real_width_mm:
        raise HTTPException(status_code=422, detail=GCODE_NEEDS_WIDTH)
    if store is None:
        raise HTTPException(status_code=503, detail="File storage is not set up yet")
    data, size = await _read_photo(photo)
    points = _json_field(quad, "The corners")
    cut = _json_field(outline, "The outline")
    try:
        crop = {
            "quad": points,
            "outline": cut,
            "real_height_mm": real_height_mm,
        }
        Crop.model_validate(crop)  # the shape of the points
    except Exception:
        raise HTTPException(
            status_code=422,
            detail="Mark four corners and, if you like, an outline of at least three points",
        ) from None
    crop_service.check_crop(points, cut, size)

    job = ScanJob(
        item_id=item_id,
        artisan_only=item.item_type == "sculpture",
        created_by=user.id,
        source_kind="photos",
        status="created",
        params={
            "shape": "relief",
            "quality": "normal",
            "gcode": gcode,
            "real_width_mm": real_width_mm,
            "label": label.strip() if label and label.strip() else None,
            "crop": crop,
        },
    )
    uow.session.add(job)
    uow.session.flush()
    key = f"scans/{job.id}/src/{uuidlib.uuid4().hex}{AREA_PHOTO_TYPES[photo.content_type]}"
    store.put_bytes(key, data, photo.content_type)
    job.source_keys, job.source_bytes, job.status = [key], len(data), "uploaded"
    uow.commit()
    return {"id": str(job.id), "status": job.status}


@router.post("/scans/{scan_id}/design")
def design_from_scan(
    scan_id: UUID,
    body: DesignFromScanIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """
    On request, from the editor: make a furniture design from a finished flat-carving
    scan of a piece. Designs are owner and artisan only, so here that means the owner.
    """
    if not iam.allowed(uow.session, user, RESTORE):
        raise HTTPException(
            status_code=403, detail="Only the owner can make a design from a scan"
        )
    job = uow.session.get(ScanJob, scan_id)
    if not job or not job.item_id:
        raise HTTPException(status_code=404, detail="Scan not found")
    design, created = design_service.design_from_scan(uow, job, user, body.name, store)
    return {
        "created": created,
        "design": {
            "id": str(design.id),
            "sku": design.sku,
            "name": design.name,
            "category": design.category,
            "has_image": bool(design.image_key),
        },
    }


@router.post("/scans/{scan_id}/make-files", status_code=201)
def make_files(
    scan_id: UUID,
    body: MakeFilesIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Ask the workshop PC for files made from a finished flat-carving scan's stored depth map
    (STL, OBJ, PLY, GLB, CNC G-code), at a real width. Only the small depth map is kept by
    default; everything else is made when someone asks, so it never piles up in storage.
    """
    job = uow.session.get(ScanJob, scan_id)
    if (
        not job
        or not job.item_id
        or (job.params or {}).get("shape") != "relief"
        or job.status != "done"
    ):
        raise HTTPException(
            status_code=404, detail="Finished flat-carving scan not found"
        )
    item = _item(uow, job.item_id)
    if item.item_type == "sculpture" and not iam.allowed(uow.session, user, RESTORE):
        raise HTTPException(
            status_code=403, detail="Sculpture scans are for the owner and artisans"
        )
    master = (
        uow.session.query(ProductAsset)
        .filter(ProductAsset.scan_id == job.id, ProductAsset.kind == "depth")
        .first()
    )
    if not master:
        raise HTTPException(
            status_code=422,
            detail="This scan kept no depth map (it was made before this feature). Mark the area again.",
        )
    width = body.real_width_mm or (job.params or {}).get("real_width_mm")
    if not width:
        raise HTTPException(
            status_code=422, detail="Enter the real width of the area in mm"
        )
    outputs = sorted(set(body.outputs))
    waiting = (
        uow.session.query(ScanJob)
        .filter(
            ScanJob.item_id == job.item_id,
            ScanJob.status.in_(("uploaded", "processing")),
            ScanJob.params["shape"].astext == "export",
            ScanJob.params["from_scan"].astext == str(job.id),
        )
        .all()
    )
    for w in waiting:  # the same request twice: do not queue it twice
        if (
            w.params.get("outputs") == outputs
            and w.params.get("real_width_mm") == width
        ):
            return {"id": str(w.id), "status": w.status}
    new = ScanJob(
        item_id=job.item_id,
        artisan_only=job.artisan_only,
        created_by=user.id,
        source_kind="photos",
        status="uploaded",
        source_keys=[master.storage_key],
        source_bytes=master.bytes,
        params={
            "shape": "export",
            "from_scan": str(job.id),
            "outputs": outputs,
            "real_width_mm": width,
            "label": (job.params or {}).get("label"),
            "gcode": "nc" in outputs,
        },
    )
    uow.session.add(new)
    uow.commit()
    return {"id": str(new.id), "status": new.status}


@router.get("/assets/{asset_id}/download")
def download_scan_file(
    asset_id: UUID,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """A file a scan made (depth map, STL, G-code...), for the editor page, which has the Lab cookie."""
    asset = uow.session.get(ProductAsset, asset_id)
    job = uow.session.get(ScanJob, asset.scan_id) if asset and asset.scan_id else None
    if not asset or not job or asset.storage != "s3":
        raise HTTPException(status_code=404, detail="File not found")
    if job.artisan_only and not iam.allowed(uow.session, user, RESTORE):
        raise HTTPException(
            status_code=403, detail="Sculpture scans are for the owner and artisans"
        )
    if store is None:
        raise HTTPException(status_code=503, detail="File storage is not set up yet")
    name = f"{'cad-folder' if asset.kind == 'cad' else asset.kind}{Path(asset.storage_key).suffix}"
    return RedirectResponse(store.presign_get(asset.storage_key, filename=name))


@router.get("/templates")
def list_templates(user: User = Depends(get_lab_editor)):
    """The built-in starting points (a bed with a crown headboard, a bed with square posts...)."""
    return [lab_templates.summary(t) for t in lab_templates.all_templates().values()]


@router.post("/items/{item_id}/apply-template")
def apply_template(
    item_id: UUID,
    body: TemplateApplyIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Start a piece from a built-in template: its own copy of the parts (and the usual hardware),
    written as formulas of the piece's overall size, to edit like any other. The piece needs its
    standard size first. Returns the solved piece.
    """
    item = _item(uow, item_id)
    template = lab_templates.all_templates().get(body.template)
    if template is None:
        raise HTTPException(status_code=404, detail="No such template")
    parts, hardware = lab_templates.build(
        template, item_id, body.wood_type, body.hardware
    )
    return _install(uow, item, parts, hardware, [], body.replace)


@router.post("/items/{item_id}/copy-parts")
def copy_parts(
    item_id: UUID,
    body: CopyPartsIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    Copy the parts of another piece (and, if asked, its hardware and carvings) onto this one. The
    formulas come across as they are, so they fit this piece's own size; the copy is separate and
    the other piece is not touched. Returns the solved piece.
    """
    item = _item(uow, item_id)
    if body.source_item_id == item_id:
        raise HTTPException(status_code=422, detail="Choose another piece to copy from")
    source = _item(uow, body.source_item_id)
    source_parts = _parts(uow, source.id)
    if not source_parts:
        raise HTTPException(
            status_code=422, detail=f"{source.name} has no parts to copy"
        )
    new_ids = {p.id: uuidlib.uuid4() for p in source_parts}
    parts = [
        FurniturePart(
            id=new_ids[p.id],
            item_id=item_id,
            name=p.name,
            wood_type=p.wood_type,
            raw_material_id=p.raw_material_id,
            l_expr=p.l_expr,
            w_expr=p.w_expr,
            t_expr=p.t_expr,
            axis=p.axis,
            x_expr=p.x_expr,
            y_expr=p.y_expr,
            z_expr=p.z_expr,
            assembly_step=p.assembly_step,
            joint_type=p.joint_type,
            joinery_note=p.joinery_note,
            sort=p.sort,  # another piece's 3D model file is not carried over
        )
        for p in source_parts
    ]
    hardware = (
        [
            FurnitureHardware(
                id=uuidlib.uuid4(),
                item_id=item_id,
                kind=h.kind,
                name=h.name,
                qty_expr=h.qty_expr,
                part_id=new_ids.get(h.part_id),
                assembly_step=h.assembly_step,
                note=h.note,
                sort=h.sort,
            )
            for h in _hardware(uow, source.id)
        ]
        if body.hardware
        else []
    )
    carvings = (
        [
            FurnitureCarving(
                id=uuidlib.uuid4(),
                item_id=item_id,
                part_id=new_ids[c.part_id],
                design_id=c.design_id,
                face=c.face,
                margin_mm=c.margin_mm,
                mirror=c.mirror,
                note=c.note,
                sort=c.sort,
            )
            for c in _carvings(uow, source.id)
            if c.part_id in new_ids
        ]
        if body.carvings
        else []
    )
    return _install(uow, item, parts, hardware, carvings, body.replace)


@router.put("/items/{item_id}/presets")
def set_presets(
    item_id: UUID,
    body: PresetsIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Small/Medium/Large overall sizes. Existing parts must still work at every size."""
    item = _item(uow, item_id)
    new = {
        k: getattr(body, k).model_dump() for k in ("S", "M", "L") if getattr(body, k)
    }
    with uow:
        item.size_presets = new or None
        _check_all(uow, item)  # raises -> rolled back
        uow.commit()
    return {"presets": lab_service.presets(item)}


@router.put("/items/{item_id}/size")
def set_size(
    item_id: UUID,
    body: SizeIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """The piece's standard overall size (L x W x H, mm). Existing parts must still work."""
    item = _item(uow, item_id)
    with uow:
        item.dimensions_mm = {"l": body.l, "w": body.w, "h": body.h}
        _check_all(uow, item)  # raises -> rolled back
        uow.commit()
    return {"dimensions_mm": item.dimensions_mm}


@router.put("/items/{item_id}/furniture")
def set_furniture(
    item_id: UUID,
    body: FurnitureIn,
    user: User = Depends(get_lab_editor),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    item = _item(uow, item_id)
    with uow:
        item.is_furniture = body.is_furniture
        uow.commit()
    return {"id": str(item.id), "is_furniture": item.is_furniture}


# ------------------------------------------------------------------ open the viewer
@router.post("/links")
def make_link(
    body: LinkIn,
    request: Request,
    user: User = Depends(get_lab_user),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """
    A 10-minute link that opens the viewer in a browser. The link is NOT a
    login: its token is scoped to the Lab and is exchanged for a Lab-only
    cookie, so it cannot call anything else.
    """
    if body.mode == "edit" and not iam.allowed(uow.session, user, "lab:part:edit"):
        raise HTTPException(
            status_code=403, detail="Only the owner or a manager can edit parts"
        )
    if body.mode == "edit":
        _item(uow, body.item_id)
    else:
        _furniture(uow, body.item_id)
    token = create_scoped_token(
        str(user.id),
        "lab-link",
        LINK_MINUTES,
        item=str(body.item_id),
        mode=body.mode,
        tv=user.token_version or 0,
    )
    path = f"/lab/open?t={token}"
    return {
        "path": path,
        "url": str(request.base_url).rstrip("/") + path,
        "expires_in": LINK_MINUTES * 60,
    }


@router.get("/open", include_in_schema=False)
def open_link(t: str, request: Request, uow: AbstractUnitOfWork = Depends(get_uow)):
    payload = verify_token(t)
    if payload.get("scope") != "lab-link" or not payload.get("item"):
        raise HTTPException(status_code=401, detail="This link is not valid")
    user = uow.users.get_by_id(payload["sub"])
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="This link is not valid")
    check_token_version(payload, user)
    mode = "edit" if payload.get("mode") == "edit" else "view"
    resp = RedirectResponse(f"/lab/{mode}/{payload['item']}", status_code=303)
    resp.set_cookie(
        LAB_COOKIE,
        create_scoped_token(
            str(user.id), "lab", SESSION_MINUTES, tv=user.token_version or 0
        ),
        max_age=SESSION_MINUTES * 60,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/lab",
    )
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "no-store"
    return resp


_UUID = r"[0-9a-fA-F-]{36}"


def _page(name: str) -> FileResponse:
    return FileResponse(STATIC_DIR / name, media_type="text/html", headers=PAGE_HEADERS)


@router.get("/view/{item_id}", include_in_schema=False)
def view_page(item_id: str):
    if not re.fullmatch(_UUID, item_id):
        raise HTTPException(status_code=404, detail="Not found")
    return _page("view.html")


@router.get("/edit/{item_id}", include_in_schema=False)
def edit_page(item_id: str):
    if not re.fullmatch(_UUID, item_id):
        raise HTTPException(status_code=404, detail="Not found")
    return _page("edit.html")
