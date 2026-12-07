"""E-way bill for timber leaving on a bill: whether one is needed, and what to enter on
ewaybillgst.gov.in. The limits are the published ones; the accountant confirms them
(EWAY_STATE_LIMITS changes a state's own limit)."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.sale import Sale
from app.models.timber import TimberLot
from app.services import letter_service

BETWEEN_STATES = Decimal("50000")
HSN = {"log": "4403", "sawn": "4407"}


def limit_for(from_state, to_state) -> Decimal:
    """A consignment worth more than this needs an e-way bill."""
    if from_state and to_state and from_state != to_state:
        return BETWEEN_STATES
    return Decimal(str(settings.EWAY_STATE_LIMITS.get(from_state, BETWEEN_STATES)))


def _state(gstin) -> str | None:
    """The first two digits of a GSTIN are the state."""
    code = (gstin or "").strip()[:2]
    return code if len(code) == 2 and code.isdigit() else None


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def summary(db: Session, sale: Sale) -> dict:
    ours = (letter_service.get_profile(db).get("gstin") or "").strip() or None
    customer = sale.customer
    theirs = (customer.gstin or "").strip() or None if customer else None
    from_state = _state(ours)
    # a counter sale with nothing said stays in our state
    to_state = sale.eway_to_state or _state(theirs) or from_state
    between = bool(from_state and to_state and from_state != to_state)
    limit = limit_for(from_state, to_state)

    lines, has_timber = [], False
    for x in sale.items:
        lot = db.get(TimberLot, x.timber_lot_id) if x.timber_lot_id else None
        has_timber = has_timber or lot is not None
        tax = _d(x.cgst_amount) + _d(x.sgst_amount)
        lines.append(
            {
                "name": x.item_name,
                "hsn": HSN[lot.form] if lot else (x.item.hsn_code if x.item else None),
                "quantity": _d(x.timber_qty) if lot else _d(x.quantity),
                "unit": x.timber_unit if lot else "piece",
                "taxable": _d(x.total_price) - tax,
                "gst_percent": _d(x.gst_percent),
            }
        )

    value = _d(sale.total_amount)
    needed = has_timber and sale.order_status != "cancelled" and value > limit
    warnings = []
    if needed and not ours:
        warnings.append("Add your GSTIN in the business details first.")
    if between:
        warnings.append(
            "This bill charged CGST and SGST. A sale to another state needs IGST: "
            "check with your accountant before sending the goods."
        )
    return {
        "needed": needed,
        "limit": limit,
        "value": value,
        "taxable": sum((x["taxable"] for x in lines), Decimal(0)),
        "cgst": sum((_d(x.cgst_amount) for x in sale.items), Decimal(0)),
        "sgst": sum((_d(x.sgst_amount) for x in sale.items), Decimal(0)),
        "between_states": between,
        "from_gstin": ours,
        "from_state": from_state,
        "to_gstin": theirs,
        "to_state": to_state,
        "to_name": customer.name if customer else None,
        "to_address": customer.address if customer else None,
        "to_pincode": customer.pincode if customer else None,
        "invoice_number": sale.invoice_number,
        "invoice_date": sale.invoice_date,
        "lines": lines,
        "warnings": warnings,
        "vehicle_no": sale.eway_vehicle_no,
        "distance_km": sale.eway_distance_km,
        "eway_bill_no": sale.eway_bill_no,
    }
