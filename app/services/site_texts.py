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


def _saved(db: Session) -> Dict[str, str]:
    return {t.key: t.value for t in db.query(SiteText).all() if t.key in _BY_KEY}


def rows(db: Session) -> List[dict]:
    """Every field with the words saved for it (None: the built-in words show)."""
    saved = _saved(db)
    return [
        {
            "key": key,
            "group": group,
            "label": label,
            "max_length": longest,
            "lines": lines,
            "original": original,
            "value": saved.get(key),
        }
        for key, group, label, longest, lines, original in FIELDS
    ]


def public(db: Session) -> Dict[str, str]:
    """Only what staff changed; the website has the rest built in."""
    return _saved(db)


def save(db: Session, key: str, value: Optional[str], user_id: UUID) -> List[dict]:
    """Save one field. Empty, or the same as the original, goes back to the original."""
    field = _BY_KEY.get(key)
    if not field:
        raise HTTPException(404, "There is no such text on the website")
    value = (value or "").replace("\r\n", "\n").strip()
    if len(value) > field[3]:
        raise HTTPException(422, f"Keep it under {field[3]} letters")
    row = db.get(SiteText, key)
    if not value or value == field[5]:
        if row:
            db.delete(row)
    else:
        row = row or SiteText(key=key)
        row.value = value
        row.updated_by = user_id
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.add(row)
    db.commit()
    return rows(db)
