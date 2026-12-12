"""
The one look every document and email shares: the logo, and the shop's name, address and
contacts from the letterhead the owner edits (PUT /letters/profile).
"""

import html
import logging
import os
from typing import Dict, List, Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

LOGO_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "logo.jpg"
)
LOGO_RATIO = 600 / 792  # width / height of app/assets/logo.jpg
WEBSITE = "vrikshastudios.com"

Head = Dict[str, Optional[str]]


def letterhead() -> Head:
    """The saved letterhead for callers without a database session; defaults if unreadable."""
    from app.db.session import SessionLocal  # late: letter_service imports much
    from app.services import letter_service

    try:
        with SessionLocal() as db:
            return letter_service.get_profile(db)
    except Exception:  # an email must still go out
        logger.exception("could not read the letterhead")
        return dict(letter_service.DEFAULT_PROFILE)


def shop_name() -> str:
    """The name on the letterhead, for subjects and sign-offs."""
    return letterhead()["name"] or "Vriksha Studios"


def address_line(head: Head) -> str:
    parts = (p.strip().rstrip(",") for p in (head.get("address") or "").splitlines())
    return ", ".join(p for p in parts if p)


def contact_lines(head: Head) -> List[str]:
    """Address, then phone, email and website, then the GSTIN once there is one."""
    reach = "   ".join(x for x in (head.get("phone"), head.get("email"), WEBSITE) if x)
    gstin = f"GSTIN: {head['gstin']}" if head.get("gstin") else ""
    return [line for line in (address_line(head), reach, gstin) if line]


def text_email(body: str, head: Head) -> str:
    """A plain-text email with the shop's name and contacts under it."""
    foot = "\n".join([head["name"] or ""] + contact_lines(head))
    return f"{body.rstrip()}\n\n-- \n{foot}\n"


def html_email(inner: str, head: Head, logo_src: Optional[str] = None) -> str:
    """`inner` (already safe HTML) between the logo and the shop's contacts."""
    e = html.escape
    src = logo_src or settings.EMAIL_LOGO_URL
    name = e(head["name"] or "")
    tagline = e(head.get("tagline") or "")
    foot = "<br>".join(e(line) for line in contact_lines(head))
    return (
        '<div style="max-width:560px;margin:0 auto;background:#ffffff;'
        'font-family:Georgia,serif;color:#3a1b04">'
        '<div style="text-align:center;padding:16px 0 12px;border-bottom:2px solid #bf830b">'
        f'<img src="{e(src)}" alt="{name}" width="96" style="display:inline-block;border:0">'
        f'<div style="font-size:13px;font-style:italic;color:#7a5a3c">{tagline}</div></div>'
        f'<div style="padding:8px 16px;font-size:16px;line-height:1.6">{inner}</div>'
        '<div style="padding:12px 16px;border-top:1px solid #e6d9c2;text-align:center;'
        f'font-size:12px;line-height:1.7;color:#7a5a3c"><b>{name}</b><br>{foot}</div></div>'
    )


def paragraphs(body: str) -> str:
    """Plain text as safe HTML paragraphs."""
    return "".join(
        "<p>" + html.escape(block).replace("\n", "<br>") + "</p>"
        for block in body.strip().split("\n\n")
    )
