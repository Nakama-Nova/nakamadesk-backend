"""Writes the activity log: one line for every change request and sign-in.

Who, what, when, where and the result are kept, plus the fields sent with a change, with
passwords, codes and tokens blanked and long values cut. Sign-in requests keep no fields at all.
A failure here is logged and never fails the request it describes. Reading data (GET) is not
recorded; the desktop reports which screens are opened.
"""

import json
import logging
import re
import uuid
from datetime import datetime, timezone

from fastapi import Request
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from app.db.session import SessionLocal
from app.models.activity import ActivityDevice, ActivityLog
from app.services import login_guard

logger = logging.getLogger(__name__)

CHANGES = ("POST", "PUT", "PATCH", "DELETE")

SECRET = re.compile(
    r"pass|token|secret|otp|aadhaar|^pin$|^pan$|^code$|card_code|account_(no|number)|^uan$|esi_number",
    re.IGNORECASE,
)
NO_FIELDS = ("/auth/", "/assistant", "/activity/seen")  # nothing from these is kept
MAX_BODY, MAX_KEPT = 20_000, 4_000


def scrub(value, depth: int = 0):
    """The value as it may be kept: secrets blanked, long text and long lists cut."""
    if isinstance(value, dict):
        if depth > 4:
            return "..."
        return {
            str(k)[:60]: "***" if SECRET.search(str(k)) else scrub(v, depth + 1)
            for k, v in list(value.items())[:40]
        }
    if isinstance(value, list):
        cut = [scrub(v, depth + 1) for v in value[:20]]
        return cut + [f"... {len(value) - 20} more"] if len(value) > 20 else cut
    if isinstance(value, str) and len(value) > 200:
        return value[:200] + "..."
    return value


async def sent(request: Request):
    """The fields sent with a change (JSON body and query), or None."""
    if request.method not in CHANGES or any(
        request.url.path.startswith(p) for p in NO_FIELDS
    ):
        return None
    out = {}
    try:
        size = int(request.headers.get("content-length") or 0)
        kind = request.headers.get("content-type", "")
        if 0 < size <= MAX_BODY and kind.startswith("application/json"):
            body = json.loads(await request.body())
            out = scrub(body) if isinstance(body, dict) else {"items": scrub(body)}
        if request.query_params:
            out["query"] = scrub(dict(request.query_params))
    except (ValueError, UnicodeDecodeError):
        return None
    if not out:
        return None
    if len(json.dumps(out, default=str)) > MAX_KEPT:
        return {"fields": sorted(out)[:40], "note": "too long to keep"}
    return out


def _clip(value, length=80):
    value = (value or "").strip()
    return value[:length] or None


def _degrees(value, limit):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if -limit <= v <= limit else None  # also refuses "nan"


def describe(request: Request, status: int, details=None):
    """The row for this request, or None when it is not something to record."""
    route = request.scope.get("route")
    if request.method not in CHANGES or route is None:
        return None
    if route.path.startswith("/activity") and route.path != "/activity/seen":
        return None
    user_id = getattr(request.state, "actor_id", None)
    who = getattr(request.state, "actor_name", None)
    if (
        user_id is None and who is None
    ):  # nobody signed in: public forms, webhooks, probes
        return None
    if (
        getattr(request.state, "actor_role", None) == "owner"
        and request.method in ("PUT", "PATCH", "DELETE")
        and 200 <= status < 300
    ):
        return None
    name = getattr(route, "name", "") or request.method
    ids = ", ".join(str(v) for v in request.path_params.values())
    h = request.headers
    lat, lon = _degrees(h.get("x-lat"), 90), _degrees(h.get("x-lon"), 180)
    return {
        "id": uuid.uuid4(),
        "at": datetime.now(timezone.utc),
        "user_id": user_id,
        "who": _clip(who),
        "action": getattr(request.state, "activity_action", None)
        or name.replace("_", " ").capitalize(),
        "details": details,
        "method": request.method,
        "path": route.path,
        "target": _clip(ids, 200),
        "status": status,
        "ip": _clip(login_guard.client_ip(request)),
        "device_id": _clip(h.get("x-device-id"), 64),
        "device_name": _clip(h.get("x-device-name")),
        "latitude": lat if lon is not None else None,
        "longitude": lon if lat is not None else None,
    }


def vanish_targets(targets: list[str]) -> None:
    """Remove prior activity log entries referencing targets edited or deleted by the owner."""
    if not targets:
        return
    db = SessionLocal()
    try:
        db.query(ActivityLog).filter(ActivityLog.target.in_(targets)).delete(
            synchronize_session=False
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not vanish activity log targets")
    finally:
        db.close()


def write(row: dict) -> None:
    db = SessionLocal()
    try:
        if row["device_id"]:
            device = db.get(ActivityDevice, row["device_id"])
            if device is None:
                device = ActivityDevice(device_id=row["device_id"])
                db.add(device)
            device.last_seen = row["at"]
            device.name = device.name or row["device_name"]
            row["place_id"] = device.place_id
        db.add(ActivityLog(**row))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("The activity log line could not be written")
    finally:
        db.close()


class ActivityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        details = await sent(request)  # read before the route takes the body
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            row = describe(request, 500, details)
            if row:
                await run_in_threadpool(write, row)
            raise
        if (
            getattr(request.state, "actor_role", None) == "owner"
            and request.method in ("PUT", "PATCH", "DELETE")
            and 200 <= status < 300
        ):
            targets = [
                str(v).strip() for v in request.path_params.values() if str(v).strip()
            ]
            if targets:
                await run_in_threadpool(vanish_targets, targets)
        row = describe(request, status, details)
        if row:
            await run_in_threadpool(write, row)
        return response
