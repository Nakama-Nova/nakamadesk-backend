"""
A tiny in-process, per-IP rate limiter for the public (no-login) endpoints.

ponytail: in memory and per process. Fine for one API process behind one
proxy; with several workers each has its own counts, so use a shared store
(Redis) or the proxy's own limiter if that ever changes. Behind a reverse
proxy run uvicorn with --proxy-headers so request.client is the real caller.
"""

import math
import os
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

from app.core.config import settings

_WINDOW_SECONDS = 60
_MAX_KEYS = 10_000
_hits: dict[tuple[str, str], deque[float]] = {}
_lock = threading.Lock()
_last_sweep = 0.0


def client_ip(request: Request) -> str:
    """
    The caller's address, used by every limiter. Forwarding headers are client-supplied
    unless a trusted proxy sets them, so they are believed only on Vercel (it sets
    x-vercel-forwarded-for itself) or when TRUST_PROXY_HEADERS is set because a proxy you
    run overwrites X-Forwarded-For. Anywhere else the socket address is used.
    """
    if os.getenv("VERCEL") or os.getenv("TRUST_PROXY_HEADERS"):
        forwarded = request.headers.get(
            "x-vercel-forwarded-for"
        ) or request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


def reset() -> None:
    """Forget all counts (used by tests)."""
    global _last_sweep
    with _lock:
        _hits.clear()
        _last_sweep = 0.0


def _prune_stale_locked(now: float) -> None:
    stale = [k for k, q in _hits.items() if not q or now - q[-1] > _WINDOW_SECONDS]
    for k in stale:
        del _hits[k]


def public_rate_limit(scope: str, per_minute: int | None = None):
    """FastAPI dependency: at most settings.PUBLIC_RATE_LIMIT (or `per_minute`) calls/minute per IP."""

    def dep(request: Request) -> None:
        global _last_sweep
        key = (scope, client_ip(request))
        limit = per_minute if per_minute is not None else settings.PUBLIC_RATE_LIMIT
        now = time.monotonic()
        with _lock:
            if now < _last_sweep or now - _last_sweep >= _WINDOW_SECONDS:
                _prune_stale_locked(now)
                _last_sweep = now
            q = _hits.get(key)
            if q is not None:
                while q and now - q[0] > _WINDOW_SECONDS:
                    q.popleft()
                if not q:
                    del _hits[key]
                    q = None
            if (q is not None and len(q) >= limit) or limit <= 0:
                retry_after = (
                    max(1, math.ceil(_WINDOW_SECONDS - (now - q[0])))
                    if q
                    else _WINDOW_SECONDS
                )
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests. Please try again in a minute.",
                    headers={"Retry-After": str(retry_after)},
                )
            if q is None:
                if len(_hits) >= _MAX_KEYS:
                    _prune_stale_locked(now)
                    while len(_hits) >= _MAX_KEYS:
                        _hits.pop(next(iter(_hits)))
                _hits[key] = deque([now])
            else:
                q.append(now)

    return dep
