"""Timber on a counter bill: a line takes pieces from one lot and bills them by cubic foot,
running foot, piece or kg, plus an optional charge (cutting, planing, carriage). The bill
keeps the volume that left the lot, so cancelling it puts back exactly that."""

import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.sale_item import SaleItem
from app.models.timber import TimberLot, TimberPrice, TimberSpecies
from app.services import timber_service as timber


def _q(v) -> Decimal:
    return Decimal(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _words(db: Session, lot: TimberLot, unit: str, qty: Decimal, pieces: int) -> str:
    species = db.get(TimberSpecies, lot.species_id)
    if lot.form == "sawn":
        size = f"{lot.length_ft:g} ft x {lot.width_in:g} x {lot.thickness_in:g} in"
    else:
        size = f"log {lot.length_ft:g} ft, girth {lot.girth_in:g} in"
    return f"{species.name if species else 'Timber'} {size} ({lot.lot_code}), {pieces} pc, {qty:g} {unit}"


def make_offcut(db: Session, parent: TimberLot, spec, most_cft, user_id, why: str):
    """A new lot for a piece cut off `parent`: same wood, place and papers, its own measures.
    It cannot hold more wood than `most_cft`, what it was cut from."""
    sizes = {
        k: getattr(spec, k) or getattr(parent, k)
        for k in ("width_in", "thickness_in", "girth_in")
    }
    if parent.form == "sawn":
        sizes["girth_in"] = None
    else:
        sizes["width_in"] = sizes["thickness_in"] = None
    try:
        cft = timber.lot_cft(
            spec.pieces, form=parent.form, length_ft=spec.length_ft, **sizes
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if cft <= 0 or cft > Decimal(str(most_cft)):
        raise HTTPException(
            status_code=422,
            detail=f"The offcut ({cft} cft) cannot be more than what it was cut from ({most_cft} cft)",
        )
    data = {
        "pieces": spec.pieces,
        "form": parent.form,
        "length_ft": spec.length_ft,
        **sizes,
        **{
            k: getattr(parent, k)
            for k in (
                "species_id",
                "grade_id",
                "place_id",
                "seasoning",
                "supplier_id",
                "permit_no",
                "permit_expiry",
            )
        },
        "notes": f"offcut of {parent.lot_code}",
    }
    return timber.receive(db, data, user_id, note=why, commit=False)


def build_line(
    db: Session, data, location_id, user_id, sale_id
) -> Tuple[SaleItem, Decimal, Decimal]:
    """Take the pieces off the lot and return (the sale line, taxable amount, tax)."""
    lot = timber.get_lot(db, data.timber_lot_id, lock=True)
    timber._guard_open(lot)
    if location_id is not None and lot.place_id != location_id:
        raise HTTPException(
            status_code=409,
            detail=f"{lot.lot_code} is in another place; move it here before selling",
        )
    pieces = data.quantity
    if pieces > lot.pieces:
        raise HTTPException(
            status_code=422, detail=f"{lot.lot_code} has {lot.pieces} piece(s) left"
        )
    cft = timber.share_cft(lot, pieces)
    qty = data.timber_qty
    if qty is None:
        qty = {
            "cft": cft,
            "rft": Decimal(str(lot.length_ft)) * pieces,
            "piece": Decimal(pieces),
        }[data.unit]
    base = _q(Decimal(data.rate) * qty) + _q(data.charge)
    gst = Decimal(data.gst_percent)
    tax = _q(base * gst / 100)
    timber.take(
        db, lot, pieces, user_id, "sale", f"sold on bill {sale_id}", commit=False
    )
    offcut = None
    if data.offcut:
        offcut = make_offcut(
            db, lot, data.offcut, cft, user_id, f"offcut kept from bill {sale_id}"
        )
    words = _words(db, lot, data.unit, qty, pieces)
    if data.charge:
        words += f" + {data.charge_note or 'charges'} {_q(data.charge)}"
    return (
        SaleItem(
            id=uuid.uuid4(),
            sale_id=sale_id,
            item_id=None,
            quantity=pieces,
            price_at_sale=_q(data.rate),
            gst_percent=gst,
            cgst_amount=tax / 2,
            sgst_amount=tax / 2,
            total_price=base + tax,
            description=words,
            timber_lot_id=lot.id,
            timber_unit=data.unit,
            timber_qty=qty,
            timber_charge=_q(data.charge),
            timber_cft=cft,
            timber_offcut_lot_id=offcut.id if offcut else None,
        ),
        base,
        tax,
    )


def take_back(db: Session, line, qty: int, done: int, spec, user_id, why: str) -> None:
    """A return puts timber back: the pieces into their lot, or, when they came back cut,
    the measured piece as a new lot. `done` is how many of the line were returned before.
    """

    def volume(n):  # running share, so part returns add up to exactly what left
        return timber.q3(Decimal(str(line.timber_cft or 0)) * n / line.quantity)

    came_back = volume(done + qty) - volume(done)
    lot = timber.get_lot(db, line.timber_lot_id, lock=True)
    if spec:
        make_offcut(db, lot, spec, came_back, user_id, why)
    elif line.timber_offcut_lot_id:
        raise HTTPException(
            status_code=422,
            detail="This timber was cut to size: measure what came back, "
            "or take it back without putting it in stock",
        )
    else:
        timber.put_back(db, lot, qty, came_back, user_id, why)


def put_back(db: Session, sale, user_id) -> None:
    """A cancelled bill: every timber line's pieces and volume go back to their lot, and an
    offcut made for it is taken out again."""
    timber_ids = {ln.id for ln in sale.items if ln.timber_lot_id}
    if any(r.sale_item_id in timber_ids for ret in sale.returns for r in ret.items):
        raise HTTPException(
            status_code=409,
            detail="Timber has been returned on this bill: return the rest instead of deleting it",
        )
    lines = sorted(
        (ln for ln in sale.items if ln.timber_lot_id),
        key=lambda ln: str(ln.timber_lot_id),
    )
    for ln in lines:  # fixed order so two cancellations cannot deadlock
        if ln.timber_offcut_lot_id:
            cut = timber.get_lot(db, ln.timber_offcut_lot_id, lock=True)
            if cut.status != "in_stock" or cut.pieces != cut.received_pieces:
                raise HTTPException(
                    status_code=409,
                    detail=f"The offcut {cut.lot_code} has already been sold or used; "
                    "this bill cannot be deleted",
                )
            timber.take(
                db,
                cut,
                cut.pieces,
                user_id,
                "write_off",
                f"bill {sale.invoice_number} cancelled",
                commit=False,
            )
        lot = timber.get_lot(db, ln.timber_lot_id, lock=True)
        timber.put_back(
            db,
            lot,
            ln.quantity,
            ln.timber_cft or 0,
            user_id,
            f"bill {sale.invoice_number} cancelled",
        )


def lots_for_sale(db: Session, place_id, q=None) -> list:
    """In-stock lots at a place, newest first, with what the picker shows."""
    from app.models.timber import TimberGrade

    rows = (
        db.query(TimberLot, TimberSpecies.name, TimberGrade.name)
        .join(TimberSpecies, TimberSpecies.id == TimberLot.species_id)
        .outerjoin(TimberGrade, TimberGrade.id == TimberLot.grade_id)
        .filter(
            TimberLot.place_id == place_id,
            TimberLot.status == "in_stock",
            TimberLot.pieces > 0,
        )
        .order_by(TimberLot.received_on.desc(), TimberLot.lot_code.desc())
        .all()
    )
    needle = (q or "").strip().lower()
    rates: dict = {}  # (species, grade or None, form) -> {unit: rate}
    for p in db.query(TimberPrice).all():
        rates.setdefault((p.species_id, p.grade_id, p.form), {})[p.unit] = p.rate
    out = []
    for lot, species, grade in rows:
        words = _words(db, lot, "", Decimal(0), 0).split(" (")[0]
        label = f"{lot.lot_code}  {words}" + (f"  {grade}" if grade else "")
        if needle and needle not in label.lower():
            continue
        out.append(
            {
                "id": lot.id,
                "lot_code": lot.lot_code,
                "label": label,
                "species": species,
                "grade": grade,
                "form": lot.form,
                "length_ft": lot.length_ft,
                "width_in": lot.width_in,
                "thickness_in": lot.thickness_in,
                "girth_in": lot.girth_in,
                "pieces": lot.pieces,
                "cft": lot.cft,
                "cft_per_piece": timber.q3(Decimal(str(lot.cft)) / lot.pieces),
                "bay": lot.bay,
                # unit -> rate before GST; the lot's grade beats the any-grade rate
                "prices": {
                    **rates.get((lot.species_id, None, lot.form), {}),
                    **rates.get((lot.species_id, lot.grade_id, lot.form), {}),
                },
            }
        )
    return out
