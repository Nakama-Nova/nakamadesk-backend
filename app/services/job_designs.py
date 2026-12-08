"""
The designs a workshop job is to carve: those of the product it makes, both the ones linked
to the product and the ones placed on its parts in the Lab. A one-off piece has no product,
so no designs.
"""

from typing import List
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.design import Design, DesignProduct
from app.models.furniture_carving import FurnitureCarving
from app.models.furniture_part import FurniturePart


def _where(carving: FurnitureCarving, part: str | None) -> str:
    text = f"{part or 'Whole piece'}, {carving.face} face"
    if carving.margin_mm:
        text += f", {carving.margin_mm} mm from the edge"
    if carving.mirror:
        text += ", mirrored"
    if carving.note:
        text += f": {carving.note}"
    return text


def of_item(db: Session, item_id: UUID | None) -> List[dict]:
    if item_id is None:
        return []
    carved: dict = {}
    rows = (
        db.query(FurnitureCarving, FurniturePart.name)
        .outerjoin(FurniturePart, FurniturePart.id == FurnitureCarving.part_id)
        .filter(FurnitureCarving.item_id == item_id)
        .order_by(FurnitureCarving.sort)
        .all()
    )
    for carving, part in rows:
        carved.setdefault(carving.design_id, []).append(_where(carving, part))
    linked = db.query(DesignProduct.design_id).filter(DesignProduct.item_id == item_id)
    designs = (
        db.query(Design)
        .filter(Design.id.in_(set(carved) | {row.design_id for row in linked}))
        .order_by(Design.name, Design.id)
        .all()
    )
    return [
        {
            "id": d.id,
            "sku": d.sku,
            "name": d.name,
            "description": d.description,
            "status": d.status,
            "has_image": bool(d.image_key),
            "carved": carved.get(d.id, []),
        }
        for d in designs
    ]
