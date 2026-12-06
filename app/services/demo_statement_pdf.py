"""The printouts of demolition: one building's statement, all buildings, and what is unsold."""

from reportlab.platypus import KeepTogether, Spacer

from app.services import report_pdf as rp
from app.services.letter_pdf_service import P, day, money, safe

KINDS = {
    "load": "Load",
    "machine": "Machine",
    "permit": "Permit",
    "fuel": "Fuel",
    "food": "Food",
    "other": "Other",
}
STATES = {
    "at_site": "At site",
    "in_yard": "In our yard",
    "sold": "Sold",
    "written_off": "Written off",
    "in_depot": "In timber depot",
}


def item_name(r) -> str:
    return rp.word(
        " ".join(x for x in (r.kind, r.wood, r.description) if x)
    ).capitalize()


def statement(b, s: dict, letterhead: dict, printed_by, signature, printed_on) -> bytes:
    """b the building, s its statement (services.demolition_service.statement), signature the
    picture of whoever prints it (or None), printed_on a date."""
    m, spent = s["money"], s["spent"]
    we_pay = m["direction"] == "we_pay"
    other = "Department representative" if b.client_kind == "government" else "Owner"
    story = [
        P("DEMOLITION STATEMENT", "title"),
        Spacer(1, 6),
        rp.facts(
            [
                ("Building", f"{safe(b.name)} ({b.code})"),
                ("Party", f"{safe(b.client_name)} ({b.client_kind})"),
                ("Contact", safe(b.contact)),
                ("Address", safe(b.address)),
                ("Order or tender", safe(b.order_no)),
                ("Agreement date", day(b.agreement_date) if b.agreement_date else "-"),
                ("Finish by", day(b.deadline) if b.deadline else "-"),
                ("Status", rp.word(b.status).capitalize()),
            ]
        ),
    ]
    story += rp.heading(
        "Money",
        rp.facts(
            [
                (
                    "Agreed amount",
                    f"{money(m['agreed'])} ({'we pay' if we_pay else 'they pay us'})",
                ),
                ("Paid so far", f"{money(m['paid'])} in {m['payments']} payment(s)"),
                ("Balance", money(m["balance"])),
                ("Deposit held", money(m["deposit_held"])),
            ]
        ),
    )
    if s["dues"]:
        rows = [[day(d.due_date), money(d.amount), safe(d.note, "")] for d in s["dues"]]
        story += rp.heading(
            "Instalments",
            rp.table(["Due on", "Amount", "Note"], rows, [35, 40, 99], (1,)),
        )
    if s["payments"]:
        rows = [
            [
                day(p.paid_on),
                rp.word(p.purpose).capitalize() + (" (voided)" if p.voided_at else ""),
                f"{rp.word(p.method)} {p.reference or ''}".strip(),
                money(p.amount),
            ]
            for p in s["payments"]
        ]
        story += rp.heading(
            "Payments",
            rp.table(["Date", "For", "How", "Amount"], rows, [30, 50, 54, 40], (3,)),
        )
    rows = [
        [
            day(c.spent_on),
            KINDS.get(c.kind, c.kind) + (" (voided)" if c.voided_at else ""),
            " ".join(
                x
                for x in (
                    c.payee,
                    c.vehicle_no,
                    f"{c.trips} trip(s)" if c.trips else None,
                    c.note,
                )
                if x
            )
            or "-",
            money(c.amount),
        ]
        for c in s["costs"]
    ]
    if spent["labour"]:
        rows.append(
            [
                "",
                "Coolies",
                f"{spent['labour_days']} day(s) on this building",
                money(spent["labour"]),
            ]
        )
    if rows:
        story += rp.heading(
            "Costs",
            rp.table(
                ["Date", "Kind", "Details", "Amount"], rows, [30, 35, 69, 40], (3,)
            ),
        )
    if s["recovered"]:
        story += rp.heading("What came out", recovered_table(s["recovered"]))
    story += rp.heading(
        "Result",
        rp.facts(
            [
                ("Sold (before tax)", money(s["sold"])),
                ("Spent", money(spent["total"])),
                ("Cash result", money(s["cash_result"])),
                ("Still unsold", f"{money(s['yard_estimate'])} (estimate)"),
                ("Result with unsold", money(s["result_with_yard"])),
            ]
        ),
    )
    left = [f"{other} of the building", safe(b.client_name)]
    story += [
        Spacer(1, 16),
        KeepTogether(rp.signatures(left, printed_by, signature, printed_on)),
    ]
    return rp.build(story, f"{b.code} {b.name}", f"{b.code} statement", letterhead)


def recovered_table(rows):
    cells = [
        [
            item_name(r),
            f"{r.quantity.normalize():f} {r.unit}",
            STATES.get(r.state, rp.word(r.state)),
            safe(r.buyer, "") if r.state == "sold" else "",
            money(
                r.sold_amount
                if r.state == "sold" and r.sold_amount is not None
                else r.estimated_value
            ),
        ]
        for r in rows
    ]
    return rp.table(
        ["Item", "Quantity", "State", "Buyer", "Sold for / worth"],
        cells,
        [46, 26, 28, 34, 40],
        (4,),
    )


def buildings(rows: list, letterhead: dict, printed_by, signature, printed_on) -> bytes:
    """rows: (building, statement) pairs. One line each: what was agreed, paid and where it stands."""
    cells = [
        [
            b.code,
            safe(b.name),
            safe(b.client_name),
            rp.word(b.status).capitalize(),
            money(s["money"]["agreed"]),
            money(s["money"]["paid"]),
            money(s["money"]["balance"]),
            money(s["cash_result"]),
        ]
        for b, s in rows
    ]
    section = (
        "Buildings",
        [
            "Code",
            "Building",
            "Party",
            "Status",
            "Agreed",
            "Paid",
            "Balance",
            "Cash result",
        ],
        cells,
        [14, 30, 26, 16, 24, 24, 24, 24],
        (4, 5, 6, 7),
    )
    return rp.render(
        "Demolition buildings",
        "Demolition list",
        [("Buildings", str(len(rows)))],
        [section],
        letterhead,
        printed_by,
        signature,
        printed_on,
    )


def for_sale(rows: list, letterhead: dict, printed_by, signature, printed_on) -> bytes:
    """rows: the unsold recovered items (services.demo_sale_service.for_sale)."""
    cells = [
        [
            r["label"],
            f"{r['quantity'].normalize():f} {r['unit']}",
            STATES.get(r["state"], rp.word(r["state"])),
            money(r["estimated_value"]),
        ]
        for r in rows
    ]
    total = sum((r["estimated_value"] for r in rows), 0)
    return rp.render(
        "Recovered items not yet sold",
        "Unsold list",
        [("Items", str(len(rows))), ("Worth, by estimate", money(total))],
        [
            (
                "Unsold",
                ["Building and item", "Quantity", "State", "Worth"],
                cells,
                [80, 30, 34, 30],
                (3,),
            )
        ],
        letterhead,
        printed_by,
        signature,
        printed_on,
    )
