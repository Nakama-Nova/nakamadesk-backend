"""E-way bill for timber leaving on a bill: whether one is needed, and what to enter on
ewaybillgst.gov.in. The limits are the published ones; the accountant confirms them
(the owner changes them under Settings, Alerts and limits)."""

import re
from datetime import timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.sale import Sale
from app.models.timber import TimberLot
from app.services import gst, letter_service, shop_settings

HSN = {"log": "4403", "sawn": "4407"}
IST_AHEAD = timedelta(hours=5, minutes=30)  # the database keeps UTC stamps

# the bulk upload layout, from the portal's "E-Waybill Attributes, JSON Schema & Sample JSON"
FILE_VERSION = "1.0.1118"
# our unit -> (the portal's unit code, how much of it one of ours is)
UNITS = {
    "cft": ("CBM", Decimal("0.0283168")),
    "rft": ("MTR", Decimal("0.3048")),
    "piece": ("PCS", Decimal(1)),
    "kg": ("KGS", Decimal(1)),
}


def limit_for(db: Session, from_state, to_state) -> Decimal:
    """A consignment worth more than this needs an e-way bill."""
    limits = shop_settings.values(db, "alerts")
    if from_state and to_state and from_state != to_state:
        return Decimal(limits["eway_between_states"])
    own = limits["eway_state_limits"].get(from_state)
    return Decimal(own or limits["eway_between_states"])


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def summary(db: Session, sale: Sale) -> dict:
    ours = (letter_service.get_profile(db).get("gstin") or "").strip() or None
    customer = sale.customer
    theirs = (customer.gstin or "").strip() or None if customer else None
    from_state = gst.state_of(ours)
    # as said here, else where the bill sends them, else the buyer's own state
    to_state = (
        sale.eway_to_state or sale.place_of_supply or gst.state_of(theirs) or from_state
    )
    between = bool(from_state and to_state and from_state != to_state)
    limit = limit_for(db, from_state, to_state)

    lines, has_timber = [], False
    for x in sale.items:
        lot = db.get(TimberLot, x.timber_lot_id) if x.timber_lot_id else None
        has_timber = has_timber or lot is not None
        tax = _d(x.cgst_amount) + _d(x.sgst_amount) + _d(x.igst_amount)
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
    cgst = sum((_d(x.cgst_amount) for x in sale.items), Decimal(0))
    sgst = sum((_d(x.sgst_amount) for x in sale.items), Decimal(0))
    igst = sum((_d(x.igst_amount) for x in sale.items), Decimal(0))
    mismatch = None
    if between and cgst + sgst:
        mismatch = (
            "This bill charged CGST and SGST, but a sale to another state needs IGST."
        )
    elif not between and igst:
        mismatch = (
            "This bill charged IGST, but the goods are shown going to your own state."
        )
    needed = has_timber and sale.order_status != "cancelled" and value > limit
    warnings = []
    if needed and not ours:
        warnings.append("Add your GSTIN in the business details first.")
    if mismatch:
        warnings.append(f"{mismatch} Check before sending the goods.")
    return {
        "needed": needed,
        "limit": limit,
        "value": value,
        "taxable": sum((x["taxable"] for x in lines), Decimal(0)),
        "cgst": cgst,
        "sgst": sgst,
        "igst": igst,
        "mismatch": mismatch,
        "between_states": between,
        "from_gstin": ours,
        "from_state": from_state,
        "to_gstin": theirs,
        "to_state": to_state,
        "to_name": customer.name if customer else None,
        "to_address": customer.address if customer else None,
        "to_pincode": customer.pincode if customer else None,
        "invoice_number": sale.invoice_number,
        "invoice_date": sale.invoice_date + IST_AHEAD,
        "lines": lines,
        "warnings": warnings,
        "vehicle_no": sale.eway_vehicle_no,
        "distance_km": sale.eway_distance_km,
        "eway_bill_no": sale.eway_bill_no,
    }


def _text(value, size) -> str:
    """Only the characters the portal takes, cut to its length."""
    return " ".join(re.sub(r"[^A-Za-z0-9@#&./,\- ]", "", value or "").split())[:size]


def _pin(value) -> int | None:
    found = re.findall(r"(?<!\d)[1-9]\d{2} ?\d{3}(?!\d)", value or "")
    return int(found[-1].replace(" ", "")) if found else None


def _money(value) -> float:
    return float(value.quantize(Decimal("0.01")))


def upload_file(db: Session, sale: Sale) -> tuple[dict | None, list[str]]:
    """The file to upload on the portal (Bulk Generation), or what is still missing."""
    s = summary(db, sale)
    shop = letter_service.get_profile(db)
    from_pin, to_pin = _pin(shop.get("address")), _pin(s["to_pincode"])
    doc_no = sale.invoice_number or ""
    missing = []
    if sale.order_status == "cancelled":
        missing.append("This bill is cancelled.")
    if s["mismatch"]:
        missing.append(s["mismatch"])
    if not s["from_gstin"] or len(s["from_gstin"]) != 15:
        missing.append("Add your 15-character GSTIN in the business details.")
    if not from_pin:
        missing.append("Add your 6-digit PIN code to your business address.")
    if not to_pin:
        missing.append("Add the customer's 6-digit PIN code.")
    if not s["vehicle_no"]:
        missing.append("Save the vehicle number.")
    if not s["distance_km"]:
        missing.append("Save the distance in km.")
    if not re.fullmatch(r"[A-Za-z0-9./-]{1,16}", doc_no):
        missing.append(
            "The invoice number must be 16 characters or fewer for the portal."
        )
    missing += [f"Add an HSN code for {x['name']}." for x in s["lines"] if not x["hsn"]]
    if missing:
        return None, missing

    items = []
    for number, x in enumerate(s["lines"], 1):
        unit, factor = UNITS.get(x["unit"], ("NOS", Decimal(1)))
        rate = float(x["gst_percent"])
        half = 0 if s["between_states"] else rate / 2
        items.append(
            {
                "itemNo": number,
                "productName": _text(x["name"], 100),
                "productDesc": _text(
                    f"{x['name']}, {float(x['quantity']):g} {x['unit']}", 100
                ),
                "hsnCode": x["hsn"],
                "quantity": float((x["quantity"] * factor).quantize(Decimal("0.001"))),
                "qtyUnit": unit,
                "taxableAmount": _money(x["taxable"]),
                "sgstRate": half,
                "cgstRate": half,
                "igstRate": rate if s["between_states"] else 0,
                "cessRate": 0,
                "cessNonAdvol": 0,
            }
        )
    main = max(s["lines"], key=lambda x: x["taxable"])["hsn"]
    to_state = int(s["to_state"])
    from_state = int(s["from_state"])
    bill = {
        "userGstin": s["from_gstin"],
        "supplyType": "O",
        "subSupplyType": 1,
        "subSupplyDesc": "",
        "docType": "INV",
        "docNo": doc_no,
        "docDate": s["invoice_date"].strftime("%d/%m/%Y"),
        "transType": 1,
        "fromGstin": s["from_gstin"],
        "fromTrdName": _text(shop.get("name"), 100),
        "fromAddr1": _text(shop.get("address"), 120),
        "fromAddr2": "",
        "fromPlace": "",
        "fromPincode": from_pin,
        "fromStateCode": from_state,
        "actualFromStateCode": from_state,
        "toGstin": s["to_gstin"] or "URP",
        "toTrdName": _text(s["to_name"], 100),
        "toAddr1": _text(s["to_address"], 120),
        "toAddr2": "",
        "toPlace": "",
        "toPincode": to_pin,
        "toStateCode": to_state,
        "actualToStateCode": to_state,
        "totalValue": _money(s["taxable"]),
        "cgstValue": _money(s["cgst"]),
        "sgstValue": _money(s["sgst"]),
        "igstValue": _money(s["igst"]),
        "cessValue": 0,
        "TotNonAdvolVal": 0,
        # round-off and anything else on the bill outside the lines
        "OthValue": _money(
            s["value"] - s["taxable"] - s["cgst"] - s["sgst"] - s["igst"]
        ),
        "totInvValue": _money(s["value"]),
        "transMode": 1,
        "transDistance": s["distance_km"],
        "transporterName": "",
        "transporterId": "",
        "transDocNo": "",
        "transDocDate": "",
        "vehicleNo": s["vehicle_no"],
        "vehicleType": "R",
        "mainHsnCode": main,
        "itemList": items,
    }
    return {"version": FILE_VERSION, "billLists": [bill]}, []
