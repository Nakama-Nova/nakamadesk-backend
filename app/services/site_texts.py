"""
Words on the website that the owner can change from the desktop app.

FIELDS is the whole list: where each one shows, how long it may be, and the words the
website has built in. The desktop draws its editor from this list, so a new field needs
a line here and one on the website, and no app update.
"""

from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_scoped_token, verify_token
from app.models.site_content import SiteText

# (key, page and part, label, longest, lines, built-in words)
FIELDS = [
    ("home.eyebrow", "Home page: top", "Small line above the headline", 60, 1,
     "Handcrafted wood furniture & carvings"),
    ("home.headline", "Home page: top", "Headline", 90, 1,
     "Wood that remembers the hands that shaped it."),
    ("home.intro", "Home page: top", "Words under the headline", 300, 3,
     "Solid-wood furniture and carved temple art, crafted in our own workshop. Choose a "
     "piece you love, or tell us what you have in mind and we will build it."),
    ("home.note", "Home page: top", "Small line under the buttons", 160, 1,
     "Nothing to pay online. We call you to confirm before you pay anything."),
    ("home.workshop_title", "Home page: our workshop", "Heading", 90, 1,
     "Made by a family of wood carvers"),
    ("home.workshop_story", "Home page: our workshop", "Your story", 800, 5,
     "Vriksha Studios grew out of a family of wood carvers. Our founder's grandfather, "
     "M. Subramani Achari of Puthur, made quality wooden carving, temple replicas among "
     "it. We still hold to that line today, in furniture and carved art from our own "
     "workshop."),
    ("home.steps", "Home page: how an order works", "Steps, one per line as  Title: words", 700, 6,
     "Choose or describe: Add a piece to your cart, or send us your idea for a custom one.\n"
     "We call you: We confirm the price, the wood and the delivery day with you.\n"
     "Pay by UPI: An advance for made-to-order pieces. Pieces in stock can be paid on delivery.\n"
     "We craft and deliver: Our own team brings it to your door and sets it up."),
    ("home.cta_title", "Home page: bottom", "Heading", 80, 1, "Have a design in mind?"),
    ("home.cta_text", "Home page: bottom", "Words", 160, 1,
     "Send us a sketch or a photo. We quote, you approve, we build."),
    ("contact.intro", "Contact page", "Words at the top", 300, 3,
     "Visit the workshop, call, or message us. We are happy to talk through an idea "
     "before you order."),
    ("contact.address", "Contact page", "Workshop address (empty: not shown)", 300, 4, ""),
    ("footer.line", "Bottom of every page", "Line under the logo", 120, 1,
     "Wood furniture and carved art, made in our own workshops."),
    ("faq.list", "Questions and answers page", "A question, its answer on the next line, then an empty line", 6000, 16,
     ""),
]  # fmt: skip
_BY_KEY = {f[0]: f for f in FIELDS}
SCOPE = "site-preview"
PREVIEW_MINUTES = 60


def _saved(db: Session) -> Dict[str, SiteText]:
    return {t.key: t for t in db.query(SiteText).all() if t.key in _BY_KEY}


def rows(db: Session) -> List[dict]:
    """Every field: what visitors see (value) and any change not published yet (draft)."""
    saved = _saved(db)
    return [
        {
            "key": key,
            "group": group,
            "label": label,
            "max_length": longest,
            "lines": lines,
            "original": original,
            "value": saved[key].value if key in saved else None,
            "draft": saved[key].draft if key in saved else None,
        }
        for key, group, label, longest, lines, original in FIELDS
    ]


def public(db: Session, preview: bool = False) -> Dict[str, str]:
    """Only what staff changed; the website has the rest built in."""
    out = {}
    for key, row in _saved(db).items():
        words = row.draft if preview and row.draft is not None else row.value
        if words:
            out[key] = words
    return out


def _keep(db: Session, row: SiteText) -> None:
    """A row that changes nothing is not kept."""
    if row.value is None and row.draft is None:
        if row in db.new:
            db.expunge(row)
        else:
            db.delete(row)
    else:
        db.add(row)


def save(db: Session, key: str, value: Optional[str], user_id: UUID) -> List[dict]:
    """
    Keep a change as a draft; visitors see nothing until `publish`.
    Empty, or the same as the original, means going back to the original.
    """
    field = _BY_KEY.get(key)
    if not field:
        raise HTTPException(404, "There is no such text on the website")
    value = (value or "").replace("\r\n", "\n").strip()
    if len(value) > field[3]:
        raise HTTPException(422, f"Keep it under {field[3]} letters")
    if value == field[5]:
        value = ""
    row = db.get(SiteText, key) or SiteText(key=key)
    row.draft = None if value == (row.value or "") else value
    row.updated_by = user_id
    row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    _keep(db, row)
    db.commit()
    return rows(db)


def publish(db: Session, user_id: UUID) -> List[dict]:
    """Put every draft on the website."""
    for row in _saved(db).values():
        if row.draft is not None:
            row.value = row.draft or None
            row.draft = None
            row.updated_by = user_id
            row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
            _keep(db, row)
    db.commit()
    return rows(db)


def discard(db: Session) -> List[dict]:
    """Throw every draft away; the website stays as it is."""
    for row in _saved(db).values():
        row.draft = None
        _keep(db, row)
    db.commit()
    return rows(db)


def preview_link(user_id: UUID) -> str:
    """The website's preview page, with a key that reads the drafts for an hour."""
    token = create_scoped_token(str(user_id), SCOPE, PREVIEW_MINUTES)
    site = settings.STOREFRONT_URL or "https://vrikshastudios.com"
    return f"{site}/preview?t={token}"


def check_preview(token: str) -> None:
    if verify_token(token).get("scope") != SCOPE:
        raise HTTPException(401, "This preview link is not valid")
