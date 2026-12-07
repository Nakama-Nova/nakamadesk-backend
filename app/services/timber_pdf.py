"""The printouts of the timber depot: the stock list, and one lot's ledger."""

from decimal import Decimal

from app.services import report_pdf as rp
from app.services.letter_pdf_service import day, money, safe


def size(lot) -> str:
    """One piece: length x width x thickness for sawn timber, length and girth for a log."""
    if lot.form == "log":
        return f"{lot.length_ft:g} ft, girth {lot.girth_in:g} in"
    return f"{lot.length_ft:g} ft x {lot.width_in:g} x {lot.thickness_in:g} in"


def name(table: dict, key) -> str:
    return safe(table.get(key), "-")


def stock(
    lots: list,
    names: dict,
    filters: str,
    letterhead: dict,
    printed_by,
    signature,
    printed_on,
) -> bytes:
    """lots: TimberLot rows. names: {"species": {id: name}, "grades": {...}, "places": {...}}."""
    pieces = sum(x.pieces for x in lots)
    cft = sum((x.cft for x in lots), Decimal(0))
    mixed = len({x.status for x in lots}) > 1  # else the heading already says which
    rows = [
        [
            safe(x.lot_code),
            name(names["species"], x.species_id)
            + (f", {name(names['grades'], x.grade_id)}" if x.grade_id else ""),
            size(x),
            str(x.pieces),
            f"{x.cft:.3f}",
            safe(f"{names['places'].get(x.place_id, '-')} {x.bay or ''}".strip()),
            rp.word(x.seasoning).capitalize(),
            day(x.received_on),
        ]
        + ([rp.word(x.status).capitalize()] if mixed else [])
        for x in lots
    ]
    columns = ["Lot", "Species, grade", "Size of a piece", "Pcs", "Cft", "Where"]
    columns += ["Seasoning", "Received"] + (["Status"] if mixed else [])
    weights = [16, 24, 28, 9, 15, 20, 18, 24] + ([14] if mixed else [])
    by_species: dict = {}
    for x in lots:
        row = by_species.setdefault(name(names["species"], x.species_id), [0, 0, 0])
        row[0] += 1
        row[1] += x.pieces
        row[2] += x.cft
    totals = [
        [n, str(a), str(b), f"{c:.3f}"] for n, (a, b, c) in sorted(by_species.items())
    ]
    about = [
        ("Lots", str(len(lots))),
        ("Pieces", str(pieces)),
        ("Volume", f"{cft:.3f} cft"),
    ]
    if filters:
        about.insert(0, ("Showing", safe(filters)))
    return rp.render(
        "Timber stock",
        "Timber stock",
        about,
        [
            (
                "Lots",
                columns,
                rows,
                weights,
                (3, 4),
            ),
            (
                "Totals by species",
                ["Species", "Lots", "Pieces", "Cft"],
                totals,
                [60, 20, 30, 30],
                (1, 2, 3),
            ),
        ],
        letterhead,
        printed_by,
        signature,
        printed_on,
        left_lines=("Counted and checked by", "Yard manager"),
    )


def ledger(
    lot,
    moves: list,
    names: dict,
    letterhead: dict,
    printed_by,
    signature,
    printed_on,
) -> bytes:
    """One lot: what it is, what it cost, and every change to it, oldest first."""
    place = names["places"].get
    rows = [
        [
            day(m.created_at),
            rp.word(m.kind).capitalize(),
            f"{m.pieces_delta:+d}",
            f"{m.cft_delta:+.3f}",
            safe(
                " ".join(
                    x
                    for x in (
                        (
                            f"from {place(m.from_place_id, '-')}"
                            if m.from_place_id
                            else ""
                        ),
                        f"to {place(m.to_place_id, '-')}" if m.to_place_id else "",
                        m.note or "",
                    )
                    if x
                ),
            ),
            name(names["users"], m.created_by),
        ]
        for m in moves
    ]
    about = [
        ("Lot", safe(lot.lot_code)),
        ("Species", name(names["species"], lot.species_id)),
        ("Grade", name(names["grades"], lot.grade_id)),
        ("Size of a piece", size(lot)),
        (
            "Received",
            f"{lot.received_pieces} pieces, {lot.received_cft:.3f} cft on {day(lot.received_on)}",
        ),
        ("Now", f"{lot.pieces} pieces, {lot.cft:.3f} cft ({rp.word(lot.status)})"),
        ("Where", safe(f"{place(lot.place_id, '-')} {lot.bay or ''}".strip())),
        ("Seasoning", rp.word(lot.seasoning).capitalize()),
        ("Permit", safe(lot.permit_no)),
    ]
    if lot.cost_total is not None:
        about.append(("Cost of the lot", money(lot.cost_total)))
    return rp.render(
        f"Timber lot {lot.lot_code}",
        f"{lot.lot_code} ledger",
        about,
        [
            (
                "Ledger",
                ["Date", "What", "Pieces", "Cft", "Details", "By"],
                rows,
                [24, 18, 14, 20, 56, 22],
                (2, 3),
            )
        ],
        letterhead,
        printed_by,
        signature,
        printed_on,
        left_lines=("Counted and checked by", "Yard manager"),
    )


UNIT_WORDS = {"cft": "cubic foot", "rft": "running foot", "piece": "piece", "kg": "kg"}


def prices(rows: list, letterhead: dict, printed_by, signature, printed_on) -> bytes:
    """rows: PriceOut, already in the order to print."""
    table = [
        [
            safe(p.species),
            safe(p.grade, "Any grade"),
            "Logs" if p.form == "log" else "Sawn",
            f"per {UNIT_WORDS[p.unit]}",
            money(p.rate),
        ]
        for p in rows
    ]
    return rp.render(
        "Timber price list",
        "Timber price list",
        [("Rates", "Before GST")],
        [
            (
                "Rates",
                ["Species", "Grade", "Kind", "Sold", "Rate"],
                table,
                [45, 30, 20, 35, 30],
                (4,),
            )
        ],
        letterhead,
        printed_by,
        signature,
        printed_on,
        left_lines=("Approved by",),
    )
