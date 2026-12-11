"""
"Continue with Google" for website shoppers. The browser gets an ID token from Google;
we check Google's signature and that it was made for our client ID, then trust the
email in it. No client secret, no Google password and no Google API access.
"""

import logging

import jwt
from fastapi import HTTPException

from app.core.config import settings

logger = logging.getLogger(__name__)

_keys = jwt.PyJWKClient("https://www.googleapis.com/oauth2/v3/certs", timeout=10)
ISSUERS = ("accounts.google.com", "https://accounts.google.com")
FAILED = "Google sign-in did not work. Try again, or use an emailed code."


def verify(credential: str) -> tuple:
    """Returns (email in lower case, name). Raises 400 for a token we do not accept."""
    if not settings.GOOGLE_CLIENT_ID:
        raise HTTPException(status_code=503, detail="Google sign-in is not set up yet")
    try:
        claims = jwt.decode(
            credential,
            _keys.get_signing_key_from_jwt(credential).key,
            algorithms=["RS256"],
            audience=settings.GOOGLE_CLIENT_ID,
            options={"require": ["exp", "iss", "aud", "email"]},
        )
    except jwt.PyJWKClientConnectionError:
        logger.exception("could not fetch Google's keys")
        raise HTTPException(status_code=503, detail=FAILED) from None
    except jwt.PyJWTError:
        raise HTTPException(status_code=400, detail=FAILED) from None

    email = str(claims["email"]).strip().lower()
    # Google only vouches for the owner of Gmail and Google Workspace addresses (`hd`).
    # For other addresses its "verified" can be out of date, so those use our code.
    ours_to_trust = claims.get("email_verified") is True and (
        email.endswith("@gmail.com") or claims.get("hd")
    )
    if claims.get("iss") not in ISSUERS or not ours_to_trust:
        raise HTTPException(status_code=400, detail=FAILED)
    name = str(claims.get("name") or email.split("@")[0]).strip()[:100]
    return email, name
