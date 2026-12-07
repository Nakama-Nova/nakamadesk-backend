"""Wakes a phone when there is news for its person.

The Firebase message carries nothing but "wake": the phone then asks GET /notifications with
its own sign-in, as it already does every 15 minutes. So no names or amounts pass through
Google, and who hears what is still decided in one place (notification_service.feed).

Off until FCM_SERVICE_ACCOUNT holds the Firebase service account (its JSON, base64).
"""

import asyncio
import base64
import json
import logging
import time

import httpx
import jwt
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.push_device import PushDevice
from app.models.user import User
from app.services import notification_service

logger = logging.getLogger(__name__)

EVERY_SECONDS = 30
_token = {"value": None, "until": 0.0}


def _account() -> dict:
    return json.loads(base64.b64decode(settings.FCM_SERVICE_ACCOUNT))


def _access_token(account: dict, client: httpx.Client) -> str:
    now = int(time.time())
    if _token["until"] > now + 60:
        return _token["value"]
    claim = {
        "iss": account["client_email"],
        "scope": "https://www.googleapis.com/auth/firebase.messaging",
        "aud": "https://oauth2.googleapis.com/token",
        "iat": now,
        "exp": now + 3600,
    }
    r = client.post(
        "https://oauth2.googleapis.com/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": jwt.encode(claim, account["private_key"], algorithm="RS256"),
        },
    )
    r.raise_for_status()
    _token.update(value=r.json()["access_token"], until=now + 3600)
    return _token["value"]


def send_wake(token: str) -> bool:
    """False when Google says this phone is gone (app removed): forget it."""
    account = _account()
    with httpx.Client(timeout=15) as client:
        r = client.post(
            "https://fcm.googleapis.com/v1/projects/"
            f"{account['project_id']}/messages:send",
            headers={"Authorization": f"Bearer {_access_token(account, client)}"},
            json={
                "message": {
                    "token": token,
                    "data": {"type": "wake"},
                    "android": {"priority": "HIGH"},
                }
            },
        )
    if r.status_code == 404:
        return False
    r.raise_for_status()
    return True


def run_once(db, send=send_wake) -> int:
    """Wake every phone whose person has news since it was last looked at."""
    woken = 0
    rows = (
        db.query(PushDevice, User)
        .join(User, User.id == PushDevice.user_id)
        .filter(User.is_active.is_(True))
        .all()
    )
    for device, user in rows:
        now = notification_service.now_utc()
        try:
            if notification_service.feed(db, user, device.checked_at, 1):
                if send(device.token):
                    woken += 1
                else:
                    db.delete(device)
                    db.commit()
                    continue
            device.checked_at = now
            db.commit()
        except Exception:  # one bad phone must not stop the others; tried again later
            db.rollback()
            logger.exception("Could not wake a phone")
    return woken


def _run_with_session() -> None:
    db = SessionLocal()
    try:
        run_once(db)
    finally:
        db.close()


async def run() -> None:
    while True:
        await asyncio.sleep(EVERY_SECONDS)
        try:
            await run_in_threadpool(_run_with_session)
        except Exception:
            logger.exception("Waking phones failed")
