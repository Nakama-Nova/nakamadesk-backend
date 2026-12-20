"""Timber depot: volume rules and the things you do to a lot.

Volume is in cubic feet (cft), the trade unit. Sawn pieces: length (ft) x width (in) x
thickness (in), divided by 144. Logs use the quarter-girth rule: (girth / 4) squared x length
/ 144, with girth in inches and length in feet. That is the common trade convention; it reads
low against the true cylinder, which is why the rule is stated on every lot, not hidden.
Every change writes a movement, so a lot's pieces and cft can always be rebuilt from its ledger.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.timber import TimberLot, TimberMovement

CFT_PER_M3 = Decimal("35.3147")
MOVEMENT_KINDS = (
    "receive",
    "move",
    "issue",
    "adjust",
    "write_off",
    "seasoning",
    "sale",
    "sale_return",
    "job_return",
)


def _d(v) -> Decimal:
    return Decimal(str(v))


def q3(v) -> Decimal:
    return _d(v).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def piece_cft(
    form: str, length_ft, width_in=None, thickness_in=None, girth_in=None
) -> Decimal:
    """Volume of ONE piece in cubic feet; ValueError (a sentence) when a measure is missing."""
    length = _d(length_ft)
    if length <= 0:
        raise ValueError("length must be more than zero")
    if form == "sawn":
        if (
            not width_in
            or not thickness_in
            or _d(width_in) <= 0
            or _d(thickness_in) <= 0
        ):
            raise ValueError("sawn timber needs width and thickness in inches")
        return _d(width_in) * _d(thickness_in) * length / 144
    if form == "log":
        if not girth_in or _d(girth_in) <= 0:
            raise ValueError("a log needs its girth in inches")
        return (_d(girth_in) / 4) ** 2 * length / 144
    raise ValueError("form must be log or sawn")


def lot_cft(pieces: int, **measures) -> Decimal:
    return q3(piece_cft(**measures) * pieces)


def q2(v) -> Decimal:
    return _d(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def to_m3(cft) -> Decimal:
    return (_d(cft) / CFT_PER_M3).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def next_code(db: Session) -> str:
    n = db.execute(text("select nextval('timber_lot_seq')")).scalar_one()
    return f"TL-{n:06d}"


def get_lot(db: Session, lot_id: UUID, lock: bool = False) -> TimberLot:
    q = db.query(TimberLot).filter(TimberLot.id == lot_id)
    lot = (q.with_for_update() if lock else q).first()
    if not lot:
        raise HTTPException(status_code=404, detail="Lot not found")
    return lot


def record(
    db,
    lot,
    kind,
    user_id,
    pieces=0,
    cft=Decimal("0"),
    frm=None,
    to=None,
    note=None,
    job_id=None,
):
    """One line in the lot's ledger. The caller commits."""
    db.add(
        TimberMovement(
            lot_id=lot.id,
            kind=kind,
            pieces_delta=pieces,
            cft_delta=cft,
            from_place_id=frm,
            to_place_id=to,
            note=note,
            job_id=job_id,
            created_by=user_id,
        )
    )


def receive(
    db: Session, data: dict, user_id, note: str = "received", commit: bool = True
) -> TimberLot:
    try:
        cft = lot_cft(
            data["pieces"],
            form=data["form"],
            length_ft=data["length_ft"],
            width_in=data.get("width_in"),
            thickness_in=data.get("thickness_in"),
            girth_in=data.get("girth_in"),
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    lot = TimberLot(
        lot_code=next_code(db),
        received_pieces=data["pieces"],
        pieces=data["pieces"],
        received_cft=cft,
        cft=cft,
        created_by=user_id,
        **{k: v for k, v in data.items() if k != "pieces"},
    )
    db.add(lot)
    db.flush()
    record(
        db,
        lot,
        "receive",
        user_id,
        data["pieces"],
        cft,
        to=lot.place_id,
        note=note,
    )
    if commit:
        db.commit()
        db.refresh(lot)
    return lot


def _guard_open(lot: TimberLot) -> None:
    if lot.status != "in_stock":
        raise HTTPException(
            status_code=409, detail=f"{lot.lot_code} is {lot.status.replace('_', ' ')}"
        )


def move(
    db: Session, lot: TimberLot, place_id, bay: Optional[str], user_id, note=None
) -> TimberLot:
    _guard_open(lot)
    frm = lot.place_id
    lot.place_id, lot.bay = place_id, bay
    record(db, lot, "move", user_id, frm=frm, to=place_id, note=note)
    db.commit()
    db.refresh(lot)
    return lot


def share_cft(lot: TimberLot, pieces: int) -> Decimal:
    """The volume `pieces` of this lot's pieces hold (the last piece takes what is left)."""
    if pieces == lot.pieces:
        return _d(lot.cft)
    return q3(_d(lot.cft) * pieces / lot.pieces)


def take(
    db: Session,
    lot: TimberLot,
    pieces: int,
    user_id,
    kind: str,
    note: str,
    commit: bool = True,
    job_id=None,
) -> TimberLot:
    """Take pieces out of a lot (issued to production, written off). The cft leaving is the
    pieces' share of what is left; the last piece takes whatever remains, so rounding never
    leaves a sliver behind."""
    _guard_open(lot)
    if pieces <= 0 or pieces > lot.pieces:
        raise HTTPException(
            status_code=422, detail=f"{lot.lot_code} has {lot.pieces} piece(s) left"
        )
    share = share_cft(lot, pieces)
    lot.pieces -= pieces
    lot.cft = _d(lot.cft) - share
    if lot.pieces == 0:
        lot.status = "written_off" if kind == "write_off" else "used_up"
    record(
        db,
        lot,
        kind,
        user_id,
        -pieces,
        -share,
        frm=lot.place_id,
        note=note,
        job_id=job_id,
    )
    if commit:
        db.commit()
        db.refresh(lot)
    return lot


def convert(
    db: Session, lot: TimberLot, pieces: int, outputs: list, user_id, on, note=None
):
    """Saw logs into sawn lots. Each size becomes its own lot with the log's wood, place and
    papers. What does not come out as sawn timber is waste, and the sawn lots carry the whole
    cost of the logs taken, split by volume. Returns (new lots, cft taken, cft sawn)."""
    _guard_open(lot)
    if lot.form != "log":
        raise HTTPException(status_code=422, detail=f"{lot.lot_code} is not a log")
    if pieces > lot.pieces:
        raise HTTPException(
            status_code=422, detail=f"{lot.lot_code} has {lot.pieces} piece(s) left"
        )
    taken = share_cft(lot, pieces)
    cfts = [
        lot_cft(
            o["pieces"],
            form="sawn",
            length_ft=o["length_ft"],
            width_in=o["width_in"],
            thickness_in=o["thickness_in"],
        )
        for o in outputs
    ]
    sawn = sum(cfts, Decimal("0"))
    if min(cfts) <= 0 or sawn > taken:
        raise HTTPException(
            status_code=422,
            detail=f"The sawn timber ({sawn} cft) cannot be more than the logs taken ({taken} cft)",
        )
    cost = None
    if lot.cost_total is not None and _d(lot.received_cft) > 0:
        cost = q2(_d(lot.cost_total) * taken / _d(lot.received_cft))
    left, made = cost, []
    for i, (o, cft) in enumerate(zip(outputs, cfts, strict=True)):
        part = None
        if cost is not None:  # the last size takes the paise that rounding left
            part = left if i == len(cfts) - 1 else q2(cost * cft / sawn)
            left -= part
        data = {
            **o,
            "form": "sawn",
            "grade_id": o.get("grade_id") or lot.grade_id,
            "bay": o.get("bay") or lot.bay,
            "species_id": lot.species_id,
            "place_id": lot.place_id,
            "seasoning": lot.seasoning,
            "seasoning_changed_on": lot.seasoning_changed_on,
            "supplier_id": lot.supplier_id,
            "permit_no": lot.permit_no,
            "permit_expiry": lot.permit_expiry,
            "cost_total": part,
            "received_on": on,
            "source_lot_id": lot.id,
        }
        why = f"sawn from {lot.lot_code}" + (f": {note}" if note else "")
        made.append(receive(db, data, user_id, note=why, commit=False))
    codes = ", ".join(x.lot_code for x in made)
    why = f"sawn into {codes}; waste {taken - sawn} cft" + (f": {note}" if note else "")
    take(db, lot, pieces, user_id, "issue", why, commit=False)
    db.commit()
    return made, taken, sawn


def put_back(db: Session, lot: TimberLot, pieces: int, cft, user_id, note: str) -> None:
    """Pieces come back to a lot (a cancelled bill or a return): the volume that left returns,
    and a lot that was closed is in stock again. The caller commits."""
    lot.pieces += pieces
    lot.cft = _d(lot.cft) + _d(cft)
    lot.status = "in_stock"
    record(db, lot, "sale_return", user_id, pieces, _d(cft), to=lot.place_id, note=note)


def adjust(
    db: Session, lot: TimberLot, counted_pieces: int, user_id, note: str
) -> TimberLot:
    """A stock count found a different number of pieces: set it, with the reason."""
    _guard_open(lot)
    if counted_pieces < 0:
        raise HTTPException(status_code=422, detail="a count cannot be negative")
    if counted_pieces == lot.pieces:
        return lot
    per = _d(lot.received_cft) / lot.received_pieces
    new_cft = q3(per * counted_pieces)
    d_pieces, d_cft = counted_pieces - lot.pieces, new_cft - _d(lot.cft)
    lot.pieces, lot.cft = counted_pieces, new_cft
    if counted_pieces == 0:
        lot.status = "written_off"
    record(db, lot, "adjust", user_id, d_pieces, d_cft, frm=lot.place_id, note=note)
    db.commit()
    db.refresh(lot)
    return lot


def set_seasoning(db: Session, lot: TimberLot, state: str, on, user_id) -> TimberLot:
    _guard_open(lot)
    lot.seasoning, lot.seasoning_changed_on = state, on
    record(db, lot, "seasoning", user_id, note=state)
    db.commit()
    db.refresh(lot)
    return lot


def yield_summary(db: Session) -> dict:
    """Summarize log-to-sawn yield %, issued CFT, and remaining yard CFT."""
    lots = db.query(TimberLot).all()
    by_id = {lot.id: lot for lot in lots}
    logs_received = sum(
        (_d(lot.received_cft) for lot in lots if lot.form == "log"), Decimal("0")
    )
    sawn_from_logs = sum(
        (
            _d(lot.received_cft)
            for lot in lots
            if lot.form == "sawn" and lot.source_lot_id
        ),
        Decimal("0"),
    )
    in_stock_cft = sum(
        (_d(lot.cft) for lot in lots if lot.status == "in_stock"), Decimal("0")
    )
    moves = (
        db.query(TimberMovement)
        .filter(TimberMovement.kind.in_(("issue", "job_return")))
        .all()
    )
    issued_cft = sum(
        (-_d(m.cft_delta) for m in moves),
        Decimal("0"),
    )
    # Per-log yield where sawn lots exist
    sawn_by_src: dict = {}
    for lot in lots:
        if lot.source_lot_id:
            sawn_by_src[lot.source_lot_id] = sawn_by_src.get(
                lot.source_lot_id, Decimal("0")
            ) + _d(lot.received_cft)
    per_log = []
    for src_id, sawn_cft in sawn_by_src.items():
        src = by_id.get(src_id)
        if not src:
            continue
        rec = _d(src.received_cft)
        pct = float((sawn_cft / rec * 100).quantize(Decimal("0.1"))) if rec > 0 else 0.0
        per_log.append(
            {
                "lot_code": src.lot_code,
                "log_cft": float(rec),
                "sawn_cft": float(sawn_cft),
                "yield_percent": pct,
            }
        )
    overall_pct = (
        float((sawn_from_logs / logs_received * 100).quantize(Decimal("0.1")))
        if logs_received > 0
        else 0.0
    )
    return {
        "logs_received_cft": float(logs_received),
        "sawn_from_logs_cft": float(sawn_from_logs),
        "overall_yield_percent": overall_pct,
        "issued_to_jobs_cft": float(max(issued_cft, Decimal("0"))),
        "in_stock_cft": float(in_stock_cft),
        "lots": per_log,
    }
