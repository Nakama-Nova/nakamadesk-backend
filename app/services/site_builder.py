"""
Dynamic WordPress-style site builder modules stored in `SiteText` (no migration needed):
  - `site.pages`: Custom CMS pages (/p/[slug]) with nav visibility and publish toggle
  - `site.promos`: Discount / coupon codes with min order, expiry, and validation
  - `site.form_fields`: Custom fields for the storefront Enquiry / Custom Order form
  - `site.plugins`: Toggleable storefront modules and webhook notification settings
"""

import json
import math
import re
from datetime import date, datetime, timezone
from typing import Dict, List
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.site_content import SiteText

PAGES_KEY = "site.pages"
PROMOS_KEY = "site.promos"
FORM_FIELDS_KEY = "site.form_fields"
PLUGINS_KEY = "site.plugins"

DEFAULT_FORM_FIELDS: List[Dict[str, object]] = [
    {
        "id": "delivery_pincode",
        "label": "Delivery pincode",
        "field_type": "text",
        "required": False,
        "options": [],
        "enabled": True,
    },
    {
        "id": "preferred_wood",
        "label": "Preferred wood",
        "field_type": "select",
        "required": False,
        "options": [
            "Burma Teak",
            "Indian Teak",
            "Sal Wood",
            "Rosewood",
            "Not sure yet",
        ],
        "enabled": True,
    },
    {
        "id": "required_by",
        "label": "Required by (month / occasion)",
        "field_type": "text",
        "required": False,
        "options": [],
        "enabled": True,
    },
]

DEFAULT_PLUGINS: Dict[str, object] = {
    "enable_custom_orders": True,
    "enable_reviews": True,
    "enable_whatsapp_button": True,
    "enable_promo_codes": True,
    "webhook_url": "",
    "notify_on_enquiry": True,
    "notify_on_order": True,
}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _today_ist() -> date:
    from datetime import timedelta

    return (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date()


def _load(db: Session, key: str, fallback):
    row = db.get(SiteText, key)
    if not row or not row.value:
        return fallback
    try:
        return json.loads(row.value)
    except (ValueError, TypeError):
        return fallback


def _save(db: Session, key: str, payload, user_id: UUID) -> None:
    row = db.get(SiteText, key) or SiteText(key=key)
    row.value = json.dumps(payload)
    row.draft = None
    row.updated_by = user_id
    row.updated_at = _now()
    db.add(row)
    db.commit()


# ---- Custom Pages ----------------------------------------------------------


def _clean_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", (raw or "").strip().lower()).strip("-")
    if not slug:
        raise HTTPException(422, "Page slug must contain letters or numbers")
    return slug[:60]


def list_pages(db: Session, *, public_only: bool = False) -> List[Dict[str, object]]:
    raw = _load(db, PAGES_KEY, [])
    if not isinstance(raw, list):
        return []
    out = []
    for p in raw:
        if not isinstance(p, dict) or not p.get("slug") or not p.get("title"):
            continue
        if public_only and not p.get("published", True):
            continue
        out.append(
            {
                "slug": str(p["slug"]),
                "title": str(p["title"]),
                "subtitle": str(p.get("subtitle") or ""),
                "body": str(p.get("body") or ""),
                "published": bool(p.get("published", True)),
                "show_in_nav": bool(p.get("show_in_nav", False)),
            }
        )
    return out


def get_public_page(db: Session, slug: str) -> Dict[str, object]:
    target = (slug or "").strip().lower()
    for p in list_pages(db, public_only=True):
        if str(p["slug"]).lower() == target:
            return p
    raise HTTPException(404, "Page not found")


def save_pages(
    db: Session, pages: List[Dict[str, object]], user_id: UUID
) -> List[Dict[str, object]]:
    cleaned = []
    seen = set()
    for p in pages:
        title = str(p.get("title") or "").strip()[:120]
        if not title:
            raise HTTPException(422, "Page title cannot be empty")
        slug = _clean_slug(str(p.get("slug") or title))
        if slug in seen:
            raise HTTPException(422, f"Duplicate page slug: {slug}")
        seen.add(slug)
        cleaned.append(
            {
                "slug": slug,
                "title": title,
                "subtitle": str(p.get("subtitle") or "").strip()[:240],
                "body": str(p.get("body") or "").strip()[:20000],
                "published": bool(p.get("published", True)),
                "show_in_nav": bool(p.get("show_in_nav", False)),
            }
        )
    _save(db, PAGES_KEY, cleaned, user_id)
    return cleaned


# ---- Promo Codes -----------------------------------------------------------


def list_promos(db: Session) -> List[Dict[str, object]]:
    raw = _load(db, PROMOS_KEY, [])
    if not isinstance(raw, list):
        return []
    out = []
    for p in raw:
        if not isinstance(p, dict) or not p.get("code"):
            continue
        out.append(
            {
                "code": str(p["code"]).upper(),
                "discount_type": (
                    "flat" if p.get("discount_type") == "flat" else "percent"
                ),
                "value": float(p.get("value") or 0),
                "min_order": float(p.get("min_order") or 0),
                "expires_on": p.get("expires_on") or None,
                "enabled": bool(p.get("enabled", True)),
                "description": str(p.get("description") or ""),
            }
        )
    return out


def save_promos(
    db: Session, promos: List[Dict[str, object]], user_id: UUID
) -> List[Dict[str, object]]:
    cleaned = []
    seen = set()
    for p in promos:
        code = re.sub(r"[^A-Z0-9_-]+", "", str(p.get("code") or "").strip().upper())[
            :24
        ]
        if not code:
            raise HTTPException(422, "Promo code cannot be empty")
        if code in seen:
            raise HTTPException(422, f"Duplicate promo code: {code}")
        seen.add(code)
        dtype = "flat" if p.get("discount_type") == "flat" else "percent"
        val = float(p.get("value") or 0)
        if not math.isfinite(val) or val <= 0 or (dtype == "percent" and val > 90):
            raise HTTPException(422, f"Invalid discount value for {code}")
        mo = float(p.get("min_order") or 0)
        if not math.isfinite(mo) or mo < 0:
            raise HTTPException(422, f"Invalid minimum order for {code}")
        exp = p.get("expires_on")
        if hasattr(exp, "isoformat"):
            exp = exp.isoformat()
        cleaned.append(
            {
                "code": code,
                "discount_type": dtype,
                "value": val,
                "min_order": max(0.0, mo),
                "expires_on": str(exp) if exp else None,
                "enabled": bool(p.get("enabled", True)),
                "description": str(p.get("description") or "").strip()[:160],
            }
        )
    _save(db, PROMOS_KEY, cleaned, user_id)
    return cleaned


def validate_promo(db: Session, code: str, order_total: float) -> Dict[str, object]:
    if not math.isfinite(order_total) or order_total < 0:
        raise HTTPException(422, "Invalid order total")
    plugins = get_plugins(db)
    if not plugins.get("enable_promo_codes", True):
        return {
            "valid": False,
            "message": "Promo codes are currently disabled.",
            "discount_amount": 0.0,
        }
    target = (code or "").strip().upper()
    promo = next((p for p in list_promos(db) if p["code"] == target), None)
    if not promo or not promo["enabled"]:
        return {
            "valid": False,
            "message": "Promo code not found or inactive.",
            "discount_amount": 0.0,
        }
    if promo["expires_on"]:
        try:
            exp_date = date.fromisoformat(str(promo["expires_on"]))
            if _today_ist() > exp_date:
                return {
                    "valid": False,
                    "message": "This promo code has expired.",
                    "discount_amount": 0.0,
                }
        except ValueError:
            pass
    if order_total < promo["min_order"]:
        return {
            "valid": False,
            "message": f"Minimum order of ₹{promo['min_order']:,.0f} required.",
            "discount_amount": 0.0,
        }
    if promo["discount_type"] == "percent":
        discount = round(order_total * (promo["value"] / 100.0), 2)
    else:
        discount = round(min(order_total, promo["value"]), 2)
    return {
        "valid": True,
        "code": promo["code"],
        "discount_type": promo["discount_type"],
        "value": promo["value"],
        "discount_amount": discount,
        "message": promo["description"]
        or f"Saved ₹{discount:,.0f} with {promo['code']}",
    }


# ---- Dynamic Enquiry Form Fields -------------------------------------------


def list_form_fields(
    db: Session, *, public_only: bool = False
) -> List[Dict[str, object]]:
    raw = _load(db, FORM_FIELDS_KEY, None)
    source = raw if isinstance(raw, list) else DEFAULT_FORM_FIELDS
    out = []
    for f in source:
        if not isinstance(f, dict) or not f.get("id") or not f.get("label"):
            continue
        if public_only and not f.get("enabled", True):
            continue
        ftype = (
            f.get("field_type")
            if f.get("field_type") in ("text", "textarea", "select")
            else "text"
        )
        opts = [str(o).strip() for o in (f.get("options") or []) if str(o).strip()]
        out.append(
            {
                "id": str(f["id"]),
                "label": str(f["label"]),
                "field_type": ftype,
                "required": bool(f.get("required", False)),
                "options": opts,
                "enabled": bool(f.get("enabled", True)),
            }
        )
    return out


def save_form_fields(
    db: Session, fields: List[Dict[str, object]], user_id: UUID
) -> List[Dict[str, object]]:
    cleaned = []
    seen = set()
    for f in fields:
        label = str(f.get("label") or "").strip()[:80]
        if not label:
            raise HTTPException(422, "Field label cannot be empty")
        fid = re.sub(
            r"[^a-z0-9_]+",
            "_",
            str(f.get("id") or label).strip().lower(),
        ).strip("_")[:40]
        if not fid:
            raise HTTPException(422, "Field ID cannot be empty")
        if fid in seen:
            raise HTTPException(422, f"Duplicate field ID: {fid}")
        seen.add(fid)
        ftype = (
            f.get("field_type")
            if f.get("field_type") in ("text", "textarea", "select")
            else "text"
        )
        opts = [
            str(o).strip()[:60] for o in (f.get("options") or []) if str(o).strip()
        ][:20]
        if ftype == "select" and not opts:
            raise HTTPException(
                422, f"Dropdown field '{label}' needs at least one option"
            )
        cleaned.append(
            {
                "id": fid,
                "label": label,
                "field_type": ftype,
                "required": bool(f.get("required", False)),
                "options": opts,
                "enabled": bool(f.get("enabled", True)),
            }
        )
    _save(db, FORM_FIELDS_KEY, cleaned, user_id)
    return cleaned


# ---- Plugins & Toggles -----------------------------------------------------


def get_plugins(db: Session, *, public: bool = False) -> Dict[str, object]:
    raw = _load(db, PLUGINS_KEY, {})
    if not isinstance(raw, dict):
        raw = {}
    out: Dict[str, object] = {
        "enable_custom_orders": bool(raw.get("enable_custom_orders", True)),
        "enable_reviews": bool(raw.get("enable_reviews", True)),
        "enable_whatsapp_button": bool(raw.get("enable_whatsapp_button", True)),
        "enable_promo_codes": bool(raw.get("enable_promo_codes", True)),
    }
    if not public:
        out["webhook_url"] = str(raw.get("webhook_url") or "")
        out["notify_on_enquiry"] = bool(raw.get("notify_on_enquiry", True))
        out["notify_on_order"] = bool(raw.get("notify_on_order", True))
    return out


def save_plugins(
    db: Session, body: Dict[str, object], user_id: UUID
) -> Dict[str, object]:
    webhook = str(body.get("webhook_url") or "").strip()
    if webhook and not re.fullmatch(r"https://[^\s<>\"']+", webhook):
        raise HTTPException(422, "Webhook URL must start with https://")
    cleaned = {
        "enable_custom_orders": bool(body.get("enable_custom_orders", True)),
        "enable_reviews": bool(body.get("enable_reviews", True)),
        "enable_whatsapp_button": bool(body.get("enable_whatsapp_button", True)),
        "enable_promo_codes": bool(body.get("enable_promo_codes", True)),
        "webhook_url": webhook[:300],
        "notify_on_enquiry": bool(body.get("notify_on_enquiry", True)),
        "notify_on_order": bool(body.get("notify_on_order", True)),
    }
    _save(db, PLUGINS_KEY, cleaned, user_id)
    return get_plugins(db, public=False)
