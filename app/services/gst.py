"""Which GST a bill carries. Goods going to another state: IGST. Staying: CGST and SGST.
States are the two-digit GST codes; ours is the start of the shop's GSTIN."""

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from app.services import letter_service

STATES = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
}


def state_of(gstin) -> str | None:
    """The first two digits of a GSTIN are the state."""
    code = (gstin or "").strip()[:2]
    return code if code in STATES else None


def shop_state(db: Session) -> str | None:
    return state_of(letter_service.get_profile(db).get("gstin"))


def place_name(code) -> str:
    return f"{STATES.get(code, 'State')} ({code})"


def apply(db: Session, sale, lines, chosen, customer) -> None:
    """Record where the goods go and, when that is another state, move each line's
    CGST and SGST into IGST. `chosen` is the cashier's word; without it the buyer's
    GSTIN decides, else they stay in our state."""
    ours = shop_state(db)
    sale.place_of_supply = (
        chosen or state_of(customer.gstin if customer else None) or ours
    )
    away = bool(ours and sale.place_of_supply != ours)
    for x in lines:
        x.igst_amount = Decimal(0)
        if away:
            x.igst_amount = Decimal(x.cgst_amount or 0) + Decimal(x.sgst_amount or 0)
            x.cgst_amount = x.sgst_amount = Decimal(0)


def _q(value) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def discount_lines(sale, lines, payable) -> None:
    """Bring a bill down to `payable` by discounting the value before GST.

    What is let off is shared over the lines by their totals, and each line's tax shrinks
    with it. Afterwards a line holds what was paid for it, and `discount` on the line and
    on the bill is the amount before GST: sub_total - discount + tax_total = total."""
    totals = [_q(x.total_price) for x in lines]
    left_off, left_total = sum(totals) - payable, sum(totals)
    sub_total = discount = tax_total = Decimal("0")
    for x, total in zip(lines, totals, strict=True):
        # a share of what is left, so the last line takes the odd paise
        share = _q(left_off * total / left_total) if left_total else Decimal("0")
        left_off, left_total = left_off - share, left_total - total
        taxes = [_q(t) for t in (x.cgst_amount, x.sgst_amount, x.igst_amount)]
        keep = (total - share) / total if total else Decimal("0")
        new = [_q(t * keep) for t in taxes]
        before = total - sum(taxes)
        x.total_price = total - share
        x.cgst_amount, x.sgst_amount, x.igst_amount = new
        x.discount = before - (x.total_price - sum(new))
        sub_total += before
        discount += x.discount
        tax_total += sum(new)
    sale.sub_total, sale.discount, sale.tax_total = sub_total, discount, tax_total
    sale.total_amount = payable
