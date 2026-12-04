"""Staff endpoints for product photos and 3D models."""

from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.api.uploads import asset_out
from app.db.deps import get_uow
from app.iam import service as iam
from app.iam.service import require
from app.models.product_asset import ProductAsset
from app.models.user import User
from app.repositories.base import AbstractUnitOfWork
from app.schemas.public import AssetResponse
from app.services import media_service
from app.services.object_store import S3Store, get_store_or_none

router = APIRouter(prefix="/items", tags=["Product assets"])


def _out(a: ProductAsset) -> AssetResponse:
    return asset_out(a)


@router.get("/{item_id}/assets", response_model=List[AssetResponse])
def list_assets(
    item_id: UUID,
    current_user: User = Depends(require("assets:file:read")),
    uow: AbstractUnitOfWork = Depends(get_uow),
):
    """Owner and manager see every product's files; an artisan only a sculpture's (their own work)."""
    item = uow.items.get_by_id(item_id)
    if not item or (
        item.item_type != "sculpture"
        and not iam.allowed(uow.session, current_user, "assets:file:read_all")
    ):
        raise HTTPException(status_code=404, detail="Product not found")
    rows = (
        uow.session.query(ProductAsset)
        .filter(ProductAsset.item_id == item_id)
        .order_by(ProductAsset.sort, ProductAsset.created_at)
        .all()
    )
    return [_out(a) for a in rows]


@router.post("/{item_id}/assets", response_model=AssetResponse, status_code=201)
def upload_asset(  # not async: DB, Pillow and storage calls all block
    item_id: UUID,
    file: UploadFile = File(...),
    alt: Optional[str] = Form(None, max_length=200),
    sort: int = Form(0, ge=-(2**31), le=2**31 - 1),  # the column is 32-bit
    current_user: User = Depends(require("assets:file:write")),
    uow: AbstractUnitOfWork = Depends(get_uow),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    """Upload a JPG/PNG/WebP photo (10 MB max) or a .glb model (25 MB max)."""
    if not uow.items.get_by_id(item_id):
        raise HTTPException(status_code=404, detail="Item not found")
    data = file.file.read(media_service.max_read_size(file.content_type or ""))
    kind, ext = media_service.validate(file.content_type or "", data)
    content_type = file.content_type
    if (
        kind == "image"
    ):  # big photos are shrunk to web size; 3D models are kept as they are
        ext, data, content_type = media_service.optimise_image(ext, data)
    key, storage = media_service.save_public(item_id, ext, data, store)
    asset = ProductAsset(
        item_id=item_id,
        kind=kind,
        storage_key=key,
        content_type=content_type,
        bytes=len(data),
        sort=sort,
        alt=alt,
        visibility="public",  # photos/models uploaded here are the public catalogue
        storage=storage,
    )
    try:
        with uow:
            uow.session.add(asset)
            uow.commit()
    except Exception:
        media_service.delete(key, storage, store)  # don't leave an orphan file behind
        raise
    uow.refresh(asset)
    return _out(asset)


@router.delete("/{item_id}/assets/{asset_id}", status_code=204)
def delete_asset(
    item_id: UUID,
    asset_id: UUID,
    current_user: User = Depends(require("assets:file:write")),
    uow: AbstractUnitOfWork = Depends(get_uow),
    store: Optional[S3Store] = Depends(get_store_or_none),
):
    asset = (
        uow.session.query(ProductAsset)
        .filter(ProductAsset.id == asset_id, ProductAsset.item_id == item_id)
        .first()
    )
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    key, storage = asset.storage_key, asset.storage
    if storage == "s3":
        if store is None:
            raise HTTPException(
                status_code=503, detail="File storage is not set up yet"
            )
        with uow:
            uow.session.delete(asset)
            uow.flush()
            try:
                store.delete(key)
            except Exception:
                raise HTTPException(
                    status_code=502, detail="Could not delete file from storage"
                ) from None
            uow.commit()
    else:
        with uow:
            uow.session.delete(asset)
            uow.commit()
        media_service.delete(key, storage, store)
