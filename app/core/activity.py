"""Writes the activity log: one line for every change request and sign-in.

Only who, what, when, where and the result are kept, never the request's body. A failure here
is logged and never fails the request it describes. Looking at screens (GET) is not recorded.
"""

import logging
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


def _clip(value, length=80):
    value = (value or "").strip()
    return value[:length] or None


def _degrees(value, limit):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if -limit <= v <= limit else None  # also refuses "nan"


def describe(request: Request, status: int):
    """The row for this request, or None when it is not something to record."""
    route = request.scope.get("route")
    if request.method not in CHANGES or route is None:
        return None
    user_id = getattr(request.state, "actor_id", None)
    who = getattr(request.state, "actor_name", None)
    if (
        user_id is None and who is None
    ):  # nobody signed in: public forms, webhooks, probes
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
        "action": name.replace("_", " ").capitalize(),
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
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            row = describe(request, 500)
            if row:
                await run_in_threadpool(write, row)
            raise
        row = describe(request, status)
        if row:
            await run_in_threadpool(write, row)
        return response
