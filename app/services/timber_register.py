"""The forest register of one yard, read from the timber ledger.

One common layout. A state's own form is matched when its blank copy is in hand."""

from collections import defaultdict
from datetime import date, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.plant_unit import PlantUnit
from app.models.sale import Sale
from app.models.supplier import Supplier
from app.models.timber import TimberLot, TimberMovement, TimberSpecies
from app.services import report_pdf as rp
from app.services.letter_pdf_service import day, safe
from app.services.profit_service import IST_AHEAD
from app.services.timber_pdf import size


def _sale_words(db: Session, note: str) -> str:
    try:
        sale = db.get(Sale, UUID(note.rsplit(" ", 1)[-1]))
    except ValueError:
        sale = None
    if not sale:
        return note
    buyer = sale.customer.name if sale.customer else "Walk-in customer"
    words = f"Bill {sale.invoice_number} to {buyer}"
    if sale.eway_vehicle_no:
        words += f", vehicle {sale.eway_vehicle_no}"
    if sale.eway_bill_no:
        words += f", e-way bill {sale.eway_bill_no}"
    return words


def build(db: Session, place_id, start: date, end: date) -> dict:
    """Rows for each part of the register, oldest first. A row's date is the day in India;
    a receipt is dated the day the lot was received, which may have been entered later.
    """
    touched = db.query(TimberMovement.lot_id).filter(
        or_(
            TimberMovement.from_place_id == place_id,
            TimberMovement.to_place_id == place_id,
        )
    )
    moves = (
        db.query(TimberMovement)
        .filter(TimberMovement.lot_id.in_(touched))
        .order_by(TimberMovement.created_at)
        .all()
    )
    lots = {
        x.id: x for x in db.query(TimberLot).filter(TimberLot.id.in_(touched)).all()
    }
    sources = {x.source_lot_id for x in lots.values() if x.source_lot_id}
    codes = dict(
        db.query(TimberLot.id, TimberLot.lot_code).filter(TimberLot.id.in_(sources))
    )
    species = dict(db.query(TimberSpecies.id, TimberSpecies.name))
    places = dict(db.query(PlantUnit.id, PlantUnit.name))
    suppliers = dict(db.query(Supplier.id, Supplier.name))

    reg: dict = {k: [] for k in ("received", "sawn", "produced", "sent", "other")}
    # what each lot held as the ledger goes by: a move records no pieces of its own
    held: dict = defaultdict(lambda: [0, Decimal(0)])
    for m in moves:
        lot, note = lots[m.lot_id], m.note or ""
        had = held[m.lot_id]
        had[0] += m.pieces_delta
        had[1] += m.cft_delta
        here_from, here_to = m.from_place_id == place_id, m.to_place_id == place_id
        if m.kind == "seasoning" or not (here_from or here_to):
            continue
        if m.kind == "move" and here_from and here_to:  # another bay of the same yard
            continue
        row = {
            "date": m.created_at.astimezone(timezone(IST_AHEAD)).date(),
            "lot": lot.lot_code,
            "species": species.get(lot.species_id, "-"),
            "kind": "Log" if lot.form == "log" else "Sawn",
            "size": size(lot),
            "pieces": abs(m.pieces_delta),
            "cft": abs(m.cft_delta),
            "permit": lot.permit_no,
            "details": note,
        }
        if m.kind == "receive" and lot.source_lot_id:
            part = "produced"
            row.update(date=lot.received_on, from_lot=codes.get(lot.source_lot_id))
        elif m.kind == "receive" and note == "received":  # from outside
            part = "received"
            row.update(
                date=lot.received_on, details=suppliers.get(lot.supplier_id) or ""
            )
        elif m.kind == "move":
            part = "received" if here_to else "sent"
            other = places.get(m.from_place_id if here_to else m.to_place_id, "-")
            row.update(
                pieces=had[0],
                cft=had[1],
                details=f"{'From' if here_to else 'To'} {other}",
            )
        elif m.kind == "issue" and note.startswith("sawn into"):
            part = "sawn"
        elif m.kind == "sale":
            part = "sent"
            row["details"] = _sale_words(db, note)
        elif m.kind == "issue":
            part = "sent"
            row["details"] = f"To production: {note}"
        else:  # returns, offcuts kept back, write-offs, stock counts
            part = "other"
            row.update(pieces=m.pieces_delta, cft=m.cft_delta)
            what = "offcut" if m.kind == "receive" else rp.word(m.kind)
            row["details"] = f"{what.capitalize()}: {note}"
        if start <= row["date"] <= end:
            reg[part].append(row)
    for rows in reg.values():
        rows.sort(key=lambda r: r["date"])
    return reg


TITLES = {
    "received": "Timber received",
    "sawn": "Logs sawn",
    "produced": "Sawn timber produced",
    "sent": "Timber sent out",
    "other": "Returns, offcuts and corrections",
}


def pdf(
    db: Session,
    yard: PlantUnit,
    start: date,
    end: date,
    letterhead: dict,
    printed_by,
    signature,
    printed_on,
) -> bytes:
    reg = build(db, yard.id, start, end)
    if sum(map(len, reg.values())) > rp.MAX_ROWS:
        raise HTTPException(422, "Too much for one register: choose a shorter period.")
    sections = []
    for part, rows in reg.items():
        table = [
            [
                day(r["date"]),
                safe(r["lot"]),
                safe(f"{r['species']}, {r['kind'].lower()}, {r['size']}"),
                str(r["pieces"]),
                f"{r['cft']:.3f}",
                safe(r["permit"], "-"),
                safe(
                    f"From log {r['from_lot']}"
                    if part == "produced"
                    else r["details"][:1].upper() + r["details"][1:]
                ),
            ]
            for r in rows
        ]
        if rows:
            pieces = sum(r["pieces"] for r in rows)
            cft = sum((r["cft"] for r in rows), Decimal(0))
            table.append(["Total", "", "", str(pieces), f"{cft:.3f}", "", ""])
        columns = ["Date", "Lot", "Wood and size", "Pcs", "Cft", "Permit", "Details"]
        sections.append(
            (TITLES[part], columns, table, [22, 21, 42, 11, 16, 18, 40], (3, 4))
        )
    about = [
        ("Yard", safe(yard.name)),
        ("Licence number", safe(yard.timber_licence_no, "Not entered")),
        ("Period", f"{day(start)} to {day(end)}"),
    ]
    return rp.render(
        "Timber register",
        "Timber register",
        about,
        sections,
        letterhead,
        printed_by,
        signature,
        printed_on,
        left_lines=("Checked by", "Forest officer"),
    )
