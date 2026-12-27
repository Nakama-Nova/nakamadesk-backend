"""
Daily 9:00 PM Owner Summary on WhatsApp.

Builds a concise end-of-day snapshot (today's sales, payment breakdown, overdue
customer balances, and budget warnings) and sends it to the owner's WhatsApp
number saved in Shop settings.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.order import Order
from app.models.sale import Sale
from app.services import budget_service, shop_settings, whatsapp_service
from app.services.profit_service import india_today


def _rupees(amount) -> str:
    val = Decimal(str(amount or 0)).quantize(Decimal("0.01"))
    return f"Rs {val:,.2f}"


def build_owner_digest_text(db: Session) -> str:
    """Build the daily owner summary text for today (IST)."""
    today = india_today()
    start_utc = datetime(
        today.year, today.month, today.day, tzinfo=timezone.utc
    ) - timedelta(hours=5, minutes=30)
    end_utc = start_utc + timedelta(days=1)

    sales = (
        db.query(Sale)
        .filter(
            Sale.status != "cancelled",
            Sale.sale_date >= start_utc.replace(tzinfo=None),
            Sale.sale_date < end_utc.replace(tzinfo=None),
        )
        .all()
    )
    sales_count = len(sales)
    sales_total = sum((Decimal(s.total_amount or 0) for s in sales), Decimal("0.00"))

    by_method = {}
    for s in sales:
        m = (s.payment_method or "unpaid").upper()
        by_method[m] = by_method.get(m, Decimal("0.00")) + Decimal(s.total_amount or 0)

    open_orders = (
        db.query(Order).filter(Order.status.notin_(("cancelled", "delivered"))).all()
    )
    due_total = Decimal("0.00")
    due_count = 0
    for o in open_orders:
        base = Decimal(
            o.final_amount if (o.final_amount or 0) > 0 else o.estimated_amount or 0
        )
        paid = Decimal(o.advance_paid or 0)
        if base > paid:
            due_total += base - paid
            due_count += 1

    alerts = []
    for b in budget_service.current_budgets(db):
        if b.get("state") in ("warning", "over"):
            alerts.append(f"{b['category']} ({b['state']})")

    lines = [
        f"Vriksha Studios — Daily Summary ({today.isoformat()})",
        f"Today's sales: {sales_count} bill(s), {_rupees(sales_total)}",
    ]
    if by_method:
        breakdown = ", ".join(
            f"{k}: {_rupees(v)}" for k, v in sorted(by_method.items())
        )
        lines.append(f"By method: {breakdown}")
    lines.append(f"Open order dues: {due_count} order(s), {_rupees(due_total)}")
    if alerts:
        lines.append(f"Budget alerts: {', '.join(alerts)}")
    return "\n".join(lines)


def send_owner_whatsapp_digest(db: Session) -> dict:
    """Send today's owner summary to the shop's configured WhatsApp number."""
    from app.services import whatsapp_bot_service

    text = build_owner_digest_text(db)
    raw_phone = shop_settings.values(db, "shop").get("whatsapp")
    to_digits = whatsapp_service.normalize_phone(raw_phone)
    if not to_digits:
        return {
            "sent": False,
            "reason": "No owner WhatsApp number configured",
            "message": text,
        }
    token, phone_id, enabled = whatsapp_bot_service.active_credentials(db)
    if not enabled and settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_ID:
        token, phone_id, enabled = (
            settings.WHATSAPP_TOKEN,
            settings.WHATSAPP_PHONE_ID,
            True,
        )
    if not enabled:
        return {
            "sent": False,
            "reason": "WhatsApp API credentials not configured",
            "to": to_digits,
            "message": text,
        }
    reset_tok = whatsapp_service._creds_override.set((token, phone_id))
    try:
        whatsapp_service._post_whatsapp(to_digits, text)
    finally:
        whatsapp_service._creds_override.reset(reset_tok)
    return {"sent": True, "to": to_digits, "message": text}


def run_digest_if_due(db: Session, now_utc: datetime | None = None) -> dict:
    """Send the daily owner WhatsApp digest once per IST day at or after 21:00 IST."""
    from app.models.shop_setting import ShopSetting

    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = (now_utc or datetime.now(timezone.utc)).astimezone(ist)
    if now_ist.hour < 21:
        return {"ran": False, "reason": "before_21_ist"}

    today_str = now_ist.date().isoformat()
    row = (
        db.query(ShopSetting)
        .filter(ShopSetting.key == "owner_digest")
        .with_for_update()
        .first()
    )
    if row and (row.values or {}).get("last_sent") == today_str:
        return {"ran": False, "reason": "already_sent_today"}

    res = send_owner_whatsapp_digest(db)
    if res.get("sent"):
        if row is None:
            row = ShopSetting(key="owner_digest", values={"last_sent": today_str})
            db.add(row)
        else:
            row.values = {**(row.values or {}), "last_sent": today_str}
        db.commit()
    return {"ran": bool(res.get("sent")), **res}
