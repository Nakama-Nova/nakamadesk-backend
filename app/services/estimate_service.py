"""
The adding up behind an estimate, and what accepting one makes.

Furniture and carving lines are costs: price = cost + profit %, one customer row per piece.
Timber lines carry selling rates: one customer row each. Demolition weighs what the
recovered material will fetch against the cost of the work, to say what we can pay for
the building or what its owner should pay us.

Nothing here commits; the caller does.
"""

from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from app.models.customer import Customer
from app.models.estimate import Estimate
from app.models.order import Order
from app.models.order_item import OrderItem
from app.models.timber import TimberGrade, TimberPrice, TimberSpecies
from app.services import order_service, pricing

CENT = Decimal("0.01")
ZERO = Decimal("0")
# keeps every worked-out figure inside what orders and letters can hold (50 crore)
MOST = Decimal("500000000")


def _money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def amount(line: dict) -> Decimal:
    return _money(Decimal(line["quantity"]) * Decimal(line["rate"]))


def _timber_rate(db, line: dict) -> None:
    """Fill a timber line's rate (and description) from the price list: the grade's own
    rate, else the one for any grade. The line keeps it, whatever the list says later.
    """
    species = db.get(TimberSpecies, line["species_id"])
    grade = db.get(TimberGrade, line["grade_id"]) if line["grade_id"] else None
    if not species or (line["grade_id"] and not grade):
        raise HTTPException(422, "That species or grade does not exist")
    if not line["description"]:
        parts = [species.name, line["form"], grade.name if grade else None]
        line["description"] = ", ".join(p for p in parts if p)
    if line["rate"] is not None:
        return
    rows = db.query(TimberPrice).filter_by(
        species_id=species.id, form=line["form"], unit=line["unit"]
    )
    rates = {str(p.grade_id) if p.grade_id else None: p.rate for p in rows}
    found = rates.get(line["grade_id"], rates.get(None))
    if found is None:
        raise HTTPException(
            422, f"No rate for {line['description']} by {line['unit']}: type one"
        )
    line["rate"] = str(found)


def resolve_lines(db, kind: str, lines: list) -> list:
    """The lines as they will be kept: every one with a description and a rate."""
    for line in lines:
        if line["section"] == "recovered" and kind != "demolition":
            raise HTTPException(
                422, "Only a demolition estimate has recovered material"
            )
        if line["species_id"]:
            if not line["form"]:
                raise HTTPException(422, "Say whether the timber is log or sawn")
            _timber_rate(db, line)
        if not line["description"] or line["rate"] is None:
            raise HTTPException(422, "Every line needs a description and a rate")
    if sum((amount(x) for x in lines), ZERO) > MOST:
        raise HTTPException(422, "The amounts are too large: check quantity and rate")
    return lines


def figures(e: Estimate) -> dict:
    """Everything worked out from the lines. `rows` is what the customer sees:
    (label, price before GST, price with GST)."""
    profit = Decimal(e.profit_percent)
    typed = e.quoted_amount
    direction = None
    if e.kind == "demolition":
        recovered = sum(
            (amount(x) for x in e.lines if x["section"] == "recovered"), ZERO
        )
        cost = sum((amount(x) for x in e.lines if x["section"] != "recovered"), ZERO)
        asked = pricing.price_from_cost(cost, profit)
        if recovered >= asked:
            direction = "we_pay"
            price = _money(recovered / (1 + profit / 100) - cost)
        else:
            direction = "they_pay"
            price = asked - recovered
        if typed is not None:
            direction, price = e.direction or direction, typed
        earned = recovered - cost + (price if direction == "they_pay" else -price)
        priced = [(e.title, price)]
    else:
        cost = sum((amount(x) for x in e.lines), ZERO)
        groups = {}
        for n, x in enumerate(e.lines):
            if e.kind == "timber":
                label = f"{x['description']}, {x['quantity']} {x['unit']}"
                key = (n, label)
            else:
                key = (None, x["piece"] or e.title)
            groups[key] = groups.get(key, ZERO) + amount(x)
        priced = [
            (label, pricing.price_from_cost(total, profit))
            for (_, label), total in groups.items()
        ]
        if typed is not None:
            priced = [(e.title, typed)]
        price = sum((p for _, p in priced), ZERO)
        earned = price - cost
    # no GST on money we pay out
    gst = ZERO if direction == "we_pay" else Decimal(e.gst_percent)
    rows = [(label, p, pricing.with_gst(p, gst)) for label, p in priced]
    total = sum((r[2] for r in rows), ZERO)
    return {
        "cost": _money(cost),
        "price": _money(price),
        "gst_amount": _money(total - price),
        "total": _money(total),
        "expected_profit": _money(earned),
        "direction": direction,
        "gst_percent": gst,
        "rows": rows,
    }


def lock(db, estimate_id) -> Estimate:
    e = db.query(Estimate).filter(Estimate.id == estimate_id).with_for_update().first()
    if not e:
        raise HTTPException(404, "Estimate not found")
    return e


def require_open(e: Estimate) -> None:
    if e.status != "open":
        raise HTTPException(409, f"This estimate is already {e.status}")


def _customer_id(db, e: Estimate):
    """The order must say who it is for: the chosen customer, else the one with that
    phone number, else a new one."""
    if e.customer_id:
        return e.customer_id
    if not e.party_phone:
        raise HTTPException(422, "Add the customer's phone number first")
    customer = db.query(Customer).filter(Customer.phone == e.party_phone).first()
    if not customer:
        customer = Customer(
            name=e.party_name, phone=e.party_phone, address=e.party_address
        )
        db.add(customer)
        db.flush()
    return customer.id


def make_order(uow, e: Estimate, user_id, expected_delivery) -> Order:
    """A draft custom order with one piece per customer row, at the quoted price."""
    worked = figures(e)
    e.customer_id = _customer_id(uow.session, e)
    order = Order(
        order_number=order_service._generate_order_number(uow),
        customer_id=e.customer_id,
        order_type="custom",
        status="draft",
        custom_specs={"estimate": e.number, "kind": e.kind},
        estimated_amount=worked["total"],
        advance_paid=0,
        final_amount=0,
        expected_delivery=expected_delivery,
        created_by=user_id,
        notes=e.notes,
        items=[
            OrderItem(
                item_name=label,
                quantity=1,
                unit_price=gross,
                gst_percent=worked["gst_percent"],
            )
            for label, _, gross in worked["rows"]
        ],
    )
    uow.session.add(order)
    uow.session.flush()
    return order
