"""
Words on the website that the owner can change from the desktop app.

FIELDS is the whole list: where each one shows, how long it may be, and the words the
website has built in. The desktop draws its editor from this list, so a new field needs
a line here and one on the website, and no app update.
"""

import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_scoped_token, verify_token
from app.models.site_content import SiteText
from app.services import media_service

PICTURE = 0  # `lines` of a field that holds a photo, not words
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
    ("about.title", "About page: top", "Headline (the last line is shown smaller)", 160, 3,
     "Three Generations. Since 1978.\nOne Living Legacy."),
    ("about.lead", "About page: top", "Line under the headline", 250, 3,
     "A family tradition of fine woodworking, temple replicas, furniture and "
     "handcrafted wooden art."),
    ("about.intro", "About page: top", "Introduction (empty line between paragraphs)", 1500, 8,
     "Some traditions are not simply inherited. They are learned, practiced, preserved"
     " and passed down through generations.\n\nVriksha Studios is rooted in a family "
     "tradition of woodworking and fine wood carving that began in 1978. What started "
     "with the hands and vision of a traditional artisan has grown into a continuing "
     "legacy of temple replicas, intricate wooden carvings, furniture and heritage-"
     "inspired creations.\n\nAcross three generations, the tools, techniques and vision "
     "have evolved, but our respect for craftsmanship remains unchanged."),
    ("about.timeline", "About page: top", "Timeline: year, title, words on three lines, then an empty line", 1500, 16,
     "1978\nThe Beginning\nMoorpa Subramanyam (Achari) establishes the family "
     "woodworking and carving tradition.\n\n1990\nThe Next Generation\nMoorpa Ramesh "
     "begins learning and working alongside his father.\n\n2006\nA New Responsibility\n"
     "Following his father's passing, Ramesh independently carries forward the craft."
     "\n\n2021\nThe End of an Era\nRamesh's active period of carrying forward the family "
     "craft concludes.\n\nToday\nVriksha Studios\nChaithanya brings a new brand identity "
     "and contemporary vision to the family legacy."),
    ("about.first_name", "About page: the three generations", "First generation: name", 80, 1,
     "Moorpa Subramanyam (Achari)"),
    ("about.first_story", "About page: the three generations", "First generation: story (start a line with - for a list)", 3000, 16,
     "Our story began with Moorpa Subramanyam, a traditional wood-carving artisan from"
     " Puthur, known as Achari.\n\nBeginning in 1978, he dedicated his life to "
     "traditional wooden craftsmanship, creating temple replicas and intricate wooden "
     "carvings inspired by Indian heritage and architecture.\n\nHis craftsmanship "
     "extended to work associated with several institutions, organisations and "
     "commercial establishments, including:\n\n- Victoria Technical Institute (VTI), "
     "Chennai\n- Tamil Nadu Government Poompuhar\n- Radha Silks\n- Sundari Silks\n- "
     "Various NGOs and other organisations\n\nHis work represented a dedication to "
     "quality, precision and the artistic traditions of Indian woodworking.\n\nA "
     "remarkable piece of this history survives in the Silver Jubilee Souvenir of the "
     "Victoria Technical Institute Staff Recreation Club, Madras, dated 28 August "
     "1983. The publication carries an advertisement under the name M. Subramani "
     "Achary, Puthur, describing the maker of quality wooden carvings, including "
     "temple replicas.\n\nHe passed away in 2006, leaving behind more than a body of "
     "work: a craft, a reputation and a tradition for the next generation to carry "
     "forward."),
    ("about.second_name", "About page: the three generations", "Second generation: name", 80, 1,
     "Moorpa Ramesh"),
    ("about.second_story", "About page: the three generations", "Second generation: story", 2500, 14,
     "The next chapter began in 1990 with his son, Moorpa Ramesh.\n\nLearning and "
     "working alongside his father, Ramesh developed his own expertise in traditional "
     "woodworking and fine wood carving.\n\nFrom 1990 to 2006, the father-and-son "
     "journey represented the passing of knowledge, skills and artistic discipline "
     "from one generation to another.\n\nFollowing his father's passing in 2006, Ramesh "
     "independently continued the family craftsmanship until 2021.\n\nFor more than "
     "three decades, his dedication helped preserve the family's traditional "
     "woodworking identity and kept the craft alive through changing times.\n\nHis "
     "journey stands as an important chapter in our family's history."),
    ("about.third_name", "About page: the three generations", "Today: name", 80, 1,
     "Chaithanya Moorpa"),
    ("about.third_story", "About page: the three generations", "Today: story", 2500, 14,
     "Today, the family tradition enters a new chapter with Chaithanya Moorpa, the "
     "next generation.\n\nAfter pursuing a career in technology and working as a "
     "Software Engineer at Tech Mahindra, Chaithanya chose to reconnect with his "
     "family's roots and take forward the heritage that has been part of his family "
     "for generations.\n\nWith a new identity, Vriksha Studios, the vision is to "
     "preserve traditional craftsmanship while introducing a contemporary approach to "
     "design, branding, customer experience and business.\n\nThe intention is not to "
     "leave the past behind, but to give it a future.\n\nBy bringing together "
     "generations of artisan knowledge and a modern entrepreneurial perspective, "
     "Vriksha Studios aims to make traditional wooden art and craftsmanship relevant "
     "to a new generation."),
    ("about.creations", "About page: the rest", "What we create: a name, words on the next line, then an empty line", 1500, 16,
     "Temple Replicas & Traditional Carvings\nWooden temple replicas and detailed "
     "carvings inspired by traditional Indian temple architecture, heritage and "
     "artistry.\n\nFine Wooden Carvings\nIntricate handcrafted wooden artwork that "
     "celebrates traditional carving techniques and artisan skill.\n\nFurniture\n"
     "Thoughtfully crafted wooden furniture that combines functionality, durability "
     "and timeless aesthetics.\n\nAntiques & Heritage-Inspired Pieces\nUnique wooden "
     "pieces inspired by traditional designs, heritage aesthetics and the beauty of "
     "aged craftsmanship.\n\nCustom Woodwork\nBespoke creations developed around "
     "individual ideas, requirements and artistic vision."),
    ("about.philosophy", "About page: the rest", "Our philosophy (empty line between paragraphs)", 1000, 8,
     "We believe wood is more than a material. It carries character, history and the "
     "potential to become something timeless.\n\nEvery creation is an opportunity to "
     "respect the natural beauty of wood, celebrate the artisan's skill and preserve "
     "the traditions that shaped our identity.\n\nWe are committed to carrying forward "
     "the craftsmanship that began generations ago while embracing new ideas and "
     "possibilities."),
    ("home.workshop_caption", "Home page: photos", "Words under the workshop photo", 120, 1,
     "The family's own advertisement, Madras, 1983."),
    ("photo.hero_left", "Home page: photos", "Photo beside the headline, left", 200, PICTURE,
     ""),
    ("photo.hero_right", "Home page: photos", "Photo beside the headline, right", 200, PICTURE,
     ""),
    ("photo.workshop", "Home page: photos", "Photo in the workshop section", 200, PICTURE,
     ""),
    ("home.crafts_title", "Home page: shop by craft", "Heading", 60, 1,
     "Shop by craft"),
    ("home.crafts", "Home page: shop by craft", "The three cards: a name, words on the next line, then an empty line", 600, 9,
     "Furniture\nChairs, tables, beds and storage in solid wood.\n\nWood carvings\nWall "
     "panels, idols, door frames and decor.\n\nCustom orders\nTell us what you need. We "
     "design and build it."),
    ("home.featured_title", "Home page: products", "Heading above the products", 60, 1,
     "Pieces from our workshop"),
    ("home.workshop_points", "Home page: our workshop", "Ticked points, one per line", 500, 5,
     "You see the price and the making time before you pay anything.\nPieces are made "
     "to order, so you can ask for another size, wood or finish.\nOur own team delivers"
     " and sets it up."),
    ("home.how_title", "Home page: how an order works", "Heading", 60, 1,
     "How an order works"),
    ("home.how_intro", "Home page: how an order works", "Words under the heading", 200, 2,
     "No online payment, no surprises. A real person talks to you before any money "
     "changes hands."),
    ("home.news_title", "Home page: newsletter", "Heading", 60, 1,
     "Notes from the workshop"),
    ("home.news_text", "Home page: newsletter", "Words", 200, 2,
     "New pieces, wood and care advice, and how custom orders come together. A short "
     "email now and then."),
    ("about.first_years", "About page: the three generations", "First generation: years", 40, 1,
     "1978 – 2006"),
    ("about.second_years", "About page: the three generations", "Second generation: years", 40, 1,
     "1990 – 2021"),
    ("about.third_years", "About page: the three generations", "Today: line in place of years", 40, 1,
     "The Legacy Continues"),
    ("about.third_role", "About page: the three generations", "Today: role", 80, 1,
     "Founder, Vriksha Studios"),
    ("about.closing_title", "About page: the rest", "Closing heading", 90, 1,
     "Three Generations. One Continuing Tradition."),
    ("about.closing_text", "About page: the rest", "Closing words (empty line between paragraphs)", 900, 8,
     "From Moorpa Subramanyam in 1978, to Moorpa Ramesh, and now Chaithanya Moorpa "
     "through Vriksha Studios.\n\nThe generations have changed. The approach has "
     "evolved. The identity has grown.\n\nBut the foundation remains the same: a deep "
     "respect for wood, craftsmanship and the art of creating something meaningful.\n\n"
     "The name has evolved. The vision has grown. But the craftsmanship remains."),
    ("custom.title", "Custom order page", "Headline", 90, 1,
     "Tell us what to build"),
    ("custom.intro", "Custom order page", "Words under the headline", 300, 3,
     "Share your idea and a few details. We will send a quote on WhatsApp. You pay an "
     "advance only after you approve it."),
    ("custom.steps", "Custom order page", "Steps, one per line as  Title: words", 700, 6,
     "Send your enquiry: Photos, size and wood. Rough ideas are fine.\nWe quote: A "
     "price and timeline on WhatsApp, usually after a short call.\nApprove and pay an "
     "advance: Pay the advance by UPI to start work.\nWe craft and deliver: You get "
     "updates as it moves through the workshop."),
    ("shop.title", "Shop page", "Headline", 60, 1,
     "Shop"),
    ("photo.craft_1", "Home page: photos", "Photo on the first card", 200, PICTURE,
     ""),
    ("photo.craft_2", "Home page: photos", "Photo on the second card", 200, PICTURE,
     ""),
    ("photo.craft_3", "Home page: photos", "Photo on the third card", 200, PICTURE,
     ""),
    ("policy.terms", "Policy pages", "Terms of sale (empty: the standard page. ## heading, - list)", 20000, 16,
     ""),
    ("policy.delivery", "Policy pages", "Delivery policy (empty: the standard page. ## heading, - list)", 20000, 16,
     ""),
    ("policy.refunds", "Policy pages", "Cancellations and refunds (empty: the standard page. ## heading, - list)", 20000, 16,
     ""),
    ("policy.privacy", "Policy pages", "Privacy policy (empty: the standard page. ## heading, - list)", 20000, 16,
     ""),
    ("policy.cookies", "Policy pages", "Cookie policy (empty: the standard page. ## heading, - list)", 20000, 16,
     ""),
]  # fmt: skip
_BY_KEY = {f[0]: f for f in FIELDS}
SCOPE = "site-preview"
PREVIEW_MINUTES = 60
# the owner's website photos live in the public store under this fixed "owner" id, like a product photo
PHOTO_MEDIA_ID = uuid.UUID("5174e000-0000-4000-8000-0000000000b2")
PHOTO_MAX = 8 * 1024 * 1024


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
    if field[4] == PICTURE and value:
        raise HTTPException(422, "This is a photo: use Change picture")
    if len(value) > field[3]:
        raise HTTPException(422, f"Keep it under {field[3]} letters")
    if value == field[5]:
        value = ""
    return _draft(db, key, value, user_id)


def save_picture(
    db: Session, key: str, content_type: str, data: bytes, store, user_id: UUID
) -> List[dict]:
    """Keep an uploaded photo (shrunk to web size) as that slot's draft."""
    field = _BY_KEY.get(key)
    if not field or field[4] != PICTURE:
        raise HTTPException(404, "There is no such photo on the website")
    kind, ext = media_service.validate(content_type, data)
    if kind != "image":
        raise HTTPException(415, "Only JPG, PNG or WebP pictures")
    if len(data) > PHOTO_MAX:
        raise HTTPException(413, "Picture too large (max 8 MB)")
    ext, data, _ = media_service.optimise_image(ext, data)
    stored, _ = media_service.save_public(PHOTO_MEDIA_ID, ext, data, store)
    # ponytail: replaced photos stay in the store (a few a year); delete them if that grows
    return _draft(db, key, media_service.url(stored), user_id)


def _draft(db: Session, key: str, value: str, user_id: UUID) -> List[dict]:
    row = db.get(SiteText, key) or SiteText(key=key)
    row.draft = None if value == (row.value or "") else value
    row.updated_by = user_id
    row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    _keep(db, row)
    db.commit()
    return rows(db)


def publish(db: Session, user_id: UUID) -> List[dict]:
    """Put every draft on the website."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for row in db.query(SiteText).all():
        if row.draft is not None and (
            row.key in _BY_KEY or row.key in ("site.theme", "site.sections")
        ):
            row.value = row.draft or None
            row.draft = None
            row.updated_by = user_id
            row.updated_at = now
            _keep(db, row)
    db.commit()
    return rows(db)


def discard(db: Session) -> List[dict]:
    """Throw every draft away; the website stays as it is."""
    for row in db.query(SiteText).all():
        if row.key in _BY_KEY or row.key in ("site.theme", "site.sections"):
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
