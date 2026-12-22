"""
WordPress-style dynamic theme & homepage section builder for the storefront.

Stored in `SiteText` under reserved keys `site.theme` and `site.sections` so it requires no
database migration and works seamlessly with draft / preview / publish workflows.
"""

import json
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.site_content import SiteText

THEME_KEY = "site.theme"
SECTIONS_KEY = "site.sections"

THEME_PRESETS: List[Dict[str, str]] = [
    {
        "id": "heritage",
        "name": "1983 Heritage",
        "description": "Warm sand and deep teak brown — classic editorial craftsmanship look.",
    },
    {
        "id": "festive",
        "name": "Festive Gold",
        "description": "Rich ivory and royal gold accents for festival and wedding seasons.",
    },
    {
        "id": "modern",
        "name": "Modern Studio",
        "description": "Crisp white and espresso contrast with clean, contemporary spacing.",
    },
    {
        "id": "monochrome",
        "name": "1983 Monochrome",
        "description": "Clean black-and-white souvenir print aesthetic.",
    },
]

DEFAULT_SECTIONS: List[Dict[str, object]] = [
    {"id": "hero", "label": "Hero Banner & Search", "enabled": True},
    {"id": "feature_banner", "label": "Feature / Video Banner", "enabled": True},
    {"id": "trust_strip", "label": "Trust Points Strip", "enabled": True},
    {"id": "crafts", "label": "Shop by Craft & Quick Filters", "enabled": True},
    {"id": "featured", "label": "Featured Workshop Pieces", "enabled": True},
    {"id": "popular", "label": "Popular & Ready-to-Ship", "enabled": True},
    {"id": "workshop", "label": "Our Workshop & 1983 Story", "enabled": True},
    {"id": "testimonials", "label": "Customer Reviews", "enabled": True},
    {"id": "how_it_works", "label": "How an Order Works", "enabled": True},
    {"id": "newsletter", "label": "Notes from the Workshop", "enabled": True},
    {"id": "cta_band", "label": "Custom Design Call-to-Action", "enabled": True},
]

DEFAULT_THEME: Dict[str, object] = {
    "preset": "heritage",
    "accent_color": "",
    "show_visitor_counter": True,
    "show_live_clock": True,
    "show_locations_map": True,
}


def _parse_json(raw: Optional[str], fallback):
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return fallback


def _merge_theme(raw: Optional[str]) -> Dict[str, object]:
    import re

    saved = _parse_json(raw, {})
    if not isinstance(saved, dict):
        saved = {}
    preset = saved.get("preset")
    valid_presets = {p["id"] for p in THEME_PRESETS}
    raw_accent = str(saved.get("accent_color") or "").strip()
    accent = raw_accent.upper() if re.fullmatch(r"#[0-9A-Fa-f]{6}", raw_accent) else ""
    return {
        "preset": preset if preset in valid_presets else DEFAULT_THEME["preset"],
        "accent_color": accent,
        "show_visitor_counter": bool(saved.get("show_visitor_counter", True)),
        "show_live_clock": bool(saved.get("show_live_clock", True)),
        "show_locations_map": bool(saved.get("show_locations_map", True)),
    }


def _merge_sections(raw: Optional[str]) -> List[Dict[str, object]]:
    saved = _parse_json(raw, [])
    by_id = {s["id"]: dict(s) for s in DEFAULT_SECTIONS}
    out: List[Dict[str, object]] = []
    seen = set()
    if isinstance(saved, list):
        for item in saved:
            if not isinstance(item, dict):
                continue
            sid = item.get("id")
            if sid in by_id and sid not in seen:
                seen.add(sid)
                out.append(
                    {
                        "id": sid,
                        "label": by_id[sid]["label"],
                        "enabled": bool(item.get("enabled", True)),
                    }
                )
    for item in DEFAULT_SECTIONS:
        if item["id"] not in seen:
            out.append(dict(item))
    return out


def _read_row_raw(row: Optional[SiteText], *, preview: bool) -> Optional[str]:
    if not row:
        return None
    if preview and row.draft is not None:
        return row.draft
    return row.value


def get_public(db: Session, *, preview: bool = False) -> Dict[str, object]:
    theme_row = db.get(SiteText, THEME_KEY)
    sec_row = db.get(SiteText, SECTIONS_KEY)
    return {
        "theme": _merge_theme(_read_row_raw(theme_row, preview=preview)),
        "sections": _merge_sections(_read_row_raw(sec_row, preview=preview)),
    }


def get_staff(db: Session) -> Dict[str, object]:
    theme_row = db.get(SiteText, THEME_KEY)
    sec_row = db.get(SiteText, SECTIONS_KEY)
    has_draft = bool(
        (theme_row and theme_row.draft is not None)
        or (sec_row and sec_row.draft is not None)
    )
    data = get_public(db, preview=True)
    data["has_draft"] = has_draft
    data["presets"] = THEME_PRESETS
    return data


def _upsert(
    db: Session, key: str, payload: str, user_id: UUID, *, publish_now: bool
) -> None:
    row = db.get(SiteText, key) or SiteText(key=key)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if publish_now:
        row.value = payload
        row.draft = None
    else:
        row.draft = None if payload == (row.value or "") else payload
    row.updated_by = user_id
    row.updated_at = now
    db.add(row)


def save(
    db: Session,
    theme: Dict[str, object],
    sections: List[Dict[str, object]],
    user_id: UUID,
    *,
    publish_now: bool = True,
) -> Dict[str, object]:
    clean_theme = _merge_theme(json.dumps(theme))
    clean_sections = _merge_sections(json.dumps(sections))
    _upsert(db, THEME_KEY, json.dumps(clean_theme), user_id, publish_now=publish_now)
    _upsert(
        db, SECTIONS_KEY, json.dumps(clean_sections), user_id, publish_now=publish_now
    )
    db.commit()
    return get_staff(db)
