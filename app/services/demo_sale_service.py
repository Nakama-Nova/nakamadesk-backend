"""What came out of a demolished building, moved into the timber depot or sold at the counter.

A counter sale marks the item sold with the bill's number; selling part of a bulk item (some of
the iron, say) splits it, so what is left stays on the building. Deleting the bill makes it
unsold again. GST is whatever the bill line says; it starts at nothing, and the accountant
decides.
"""

import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Tuple

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.demolition import DemoBuilding, DemoRecovered
from app.models.sale import Sale
from app.models.sale_item import SaleItem
from app.models.timber import TimberLot, TimberSpecies
from app.services import timber_service as timber
from app.services.labour_service import today

UNSOLD = ("at_site", "in_yard")
KIND_WORDS = {
    "wood_scrap": "wood scrap",
    "carved": "carved work",
    "brick": "brick or stone",
}
WOOD_WORDS = {
    "burma_teak": "Burma teak",
    "balharshah_teak": "Balharshah teak",
    "country_teak": "country teak",
    "other": "wood",
}


def _q(v) -> Decimal:
    return Decimal(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def words(item: DemoRecovered) -> str:
    what = KIND_WORDS.get(item.kind, item.kind)
    wood = WOOD_WORDS.get(item.wood or "", "")
    text = f"{wood} {what}".strip()
    if item.description:
        text += f", {item.description}"
    return text[0].upper() + text[1:]


def get_item(db: Session, item_id, lock: bool = False) -> DemoRecovered:
    q = db.query(DemoRecovered).filter(DemoRecovered.id == item_id)
    row = (q.with_for_update() if lock else q).first()
    if not row:
        raise HTTPException(status_code=404, detail="Recovered item not found")
    return row


def _unsold(row: DemoRecovered) -> None:
    if row.state not in UNSOLD:
        raise HTTPException(
            status_code=409,
            detail=f"{words(row)} is {row.state.replace('_', ' ')}",
        )


def to_timber(db: Session, item: DemoRecovered, data, user_id) -> TimberLot:
    """Receive a recovered log or timber into the depot as a lot of its own."""
    _unsold(item)
    if not db.get(TimberSpecies, data.species_id):
        raise HTTPException(status_code=404, detail="Species not found")
    building = db.get(DemoBuilding, item.building_id)
    lot = timber.receive(
        db,
        {
            **data.model_dump(),
            "seasoning": "air_dried",  # it has stood in a building for years
            "notes": f"from {building.code} {building.name}: {words(item)}"[:300],
        },
        user_id,
        note=f"recovered from {building.code}",
        commit=False,
    )
    item.state, item.timber_lot_id = "in_depot", lot.id
    db.commit()
    db.refresh(lot)
    return lot


def build_line(
    db: Session, data, user_id, sale_id, invoice: str
) -> Tuple[SaleItem, Decimal, Decimal]:
    """Sell (part of) a recovered item on a bill: (the line, taxable amount, tax)."""
    item = get_item(db, data.demo_item_id, lock=True)
    _unsold(item)
    qty = data.demo_qty if data.demo_qty is not None else item.quantity
    if qty > item.quantity:
        raise HTTPException(
            status_code=422,
            detail=f"Only {item.quantity:g} {item.unit} of {words(item)}",
        )
    base = _q(data.rate)  # the price agreed for this quantity
    gst = Decimal(data.demo_gst)
    tax = _q(base * gst / 100)
    if qty < item.quantity:  # the rest stays on the building
        share = _q(item.estimated_value * qty / item.quantity)
        sold = DemoRecovered(
            id=uuid.uuid4(),
            building_id=item.building_id,
            kind=item.kind,
            wood=item.wood,
            description=item.description,
            quantity=qty,
            unit=item.unit,
            estimated_value=share,
            state=item.state,
            created_by=user_id,
        )
        item.quantity -= qty
        item.estimated_value -= share
        db.add(sold)
        db.flush()
        item = sold
    item.state_before, item.state = item.state, "sold"
    item.sold_on, item.sold_amount, item.sold_tax = today(), base, tax
    item.sale_reference = invoice
    item.sale_basis = data.sale_basis
    item.weight_kg, item.weigh_slip = data.weight_kg, data.weigh_slip
    text = f"{words(item)}, {qty:g} {item.unit}"
    if data.weight_kg:
        text += f", {data.weight_kg:g} kg" + (
            f" (slip {data.weigh_slip})" if data.weigh_slip else ""
        )
    line = SaleItem(
        id=uuid.uuid4(),
        sale_id=sale_id,
        item_id=None,
        quantity=1,
        price_at_sale=base,
        gst_percent=gst,
        cgst_amount=tax / 2,
        sgst_amount=tax / 2,
        total_price=base + tax,
        description=text[:300],
        demo_item_id=item.id,
        demo_qty=qty,
    )
    return line, base, tax


def put_back(db: Session, sale) -> None:
    """A deleted bill: what it sold is unsold again."""
    for line in sale.items:
        if not line.demo_item_id:
            continue
        item = get_item(db, line.demo_item_id, lock=True)
        item.state, item.state_before = item.state_before or "in_yard", None
        item.sold_on = item.sold_amount = item.sold_tax = None
        item.sale_reference = item.sale_basis = item.weigh_slip = None
        item.weight_kg = None


def for_sale(db: Session, q: str = None, scope=None) -> list:
    """Unsold recovered items, newest first, for the counter's picker."""
    query = (
        db.query(DemoRecovered, DemoBuilding.code)
        .join(DemoBuilding, DemoBuilding.id == DemoRecovered.building_id)
        .filter(DemoRecovered.state.in_(UNSOLD))
    )
    if scope:
        query = scope(query)
    rows = query.order_by(DemoRecovered.created_at.desc(), DemoRecovered.id).all()
    needle = (q or "").strip().lower()
    out = []
    for item, code in rows:
        label = f"{code}  {words(item)}"
        if needle and needle not in label.lower():
            continue
        out.append(
            {
                "id": item.id,
                "label": label,
                "quantity": item.quantity,
                "unit": item.unit,
                "estimated_value": item.estimated_value,
                "state": item.state,
            }
        )
    return out


def sold_from_depot(db: Session, items: list):
    """For items moved to the depot: (money their lots have fetched on live bills, what is
    still unsold of their estimates)."""
    sold, unsold = Decimal("0"), Decimal("0")
    for item in items:
        if item.state != "in_depot" or not item.timber_lot_id:
            continue
        lines = (
            db.query(SaleItem, Sale)
            .join(Sale, Sale.id == SaleItem.sale_id)
            .filter(
                SaleItem.timber_lot_id == item.timber_lot_id,
                func.coalesce(Sale.order_status, "completed") != "cancelled",
            )
            .all()
        )
        for line, sale in lines:
            back = sale.returned_quantities.get(line.id, 0)
            tax = line.cgst_amount + line.sgst_amount + (line.igst_amount or 0)
            net = line.total_price - tax
            sold += _q(net * (line.quantity - back) / line.quantity)
        lot = db.get(TimberLot, item.timber_lot_id)
        if lot and lot.received_cft:
            unsold += _q(item.estimated_value * lot.cft / lot.received_cft)
    return sold, unsold
