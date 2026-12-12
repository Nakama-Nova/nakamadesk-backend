"""
Redis cache for what website visitors read: catalogue, journal, banner, comments.

Cache-aside: a miss is answered from Postgres and kept for TTL_SECONDS. Every key
carries a version number, and saving anything the website shows bumps the number, so
the old answers are never read again (Redis throws them out when they expire).

Off until REDIS_URL is set. If Redis is down, every request is answered from Postgres.

# ponytail: one version for the whole website, so a sale (it changes stock) empties
# all of it; version per page only if the hit rate is ever too low.
"""

import hashlib
import logging

from fastapi import Request, Response
from sqlalchemy import event
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings

logger = logging.getLogger(__name__)

TTL_SECONDS = 60  # also how late a dated banner may appear or disappear
VERSION_KEY = "public:version"
PATHS = (
    "/public/catalog",
    "/public/recommendations",
    "/public/journal",
    "/public/announcement",
    "/public/banner",
    "/public/comments",
    "/public/settings",
)
TABLES = {
    "items",
    "categories",
    "product_assets",
    "product_ribbons",
    "site_announcements",
    "site_banners",
    "journal_posts",
    "journal_photos",
    "customer_comments",
    "business_profile",
    "shop_settings",
}

_client = None
if settings.REDIS_URL:
    import redis

    # short timeouts: a stuck Redis must cost less than the query it saves
    _client = redis.Redis.from_url(
        settings.REDIS_URL, socket_timeout=0.2, socket_connect_timeout=0.2
    )


def _lookup(path: str, query: str):
    """(key, saved body or None). The key is None when Redis cannot be reached."""
    try:
        version = int(_client.get(VERSION_KEY) or 0)
        digest = hashlib.sha256(f"{path}?{query}".encode()).hexdigest()
        key = f"public:{version}:{digest}"
        return key, _client.get(key)
    except Exception:
        logger.warning("Redis cannot be read", exc_info=True)
        return None, None


def _store(key: str, body: bytes) -> None:
    try:
        _client.set(key, body, ex=TTL_SECONDS)
    except Exception:
        logger.warning("Redis cannot be written", exc_info=True)


def clear() -> None:
    """Forget every saved answer."""
    if _client is None:
        return
    try:
        _client.incr(VERSION_KEY)
    except Exception:  # what is saved still expires after TTL_SECONDS
        logger.warning("Redis cache could not be cleared", exc_info=True)


class PublicCacheMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if (
            _client is None
            or request.method != "GET"
            or not any(path == p or path.startswith(p + "/") for p in PATHS)
        ):
            return await call_next(request)
        key, saved = await run_in_threadpool(_lookup, path, request.url.query)
        if saved is not None:
            return Response(
                saved, media_type="application/json", headers={"X-Cache": "HIT"}
            )
        response = await call_next(request)
        if key is None or response.status_code != 200:
            return response
        body = b"".join([chunk async for chunk in response.body_iterator])
        await run_in_threadpool(_store, key, body)
        headers = dict(response.headers)
        headers["X-Cache"] = "MISS"
        return Response(body, headers=headers)


# --- clearing: note what a transaction touches, clear once it has ended -------------


def _note(session: Session, tables) -> None:
    if TABLES.intersection(tables):
        session.info["public_cache_dirty"] = True


@event.listens_for(Session, "after_flush")
def _after_flush(session, _context):
    changed = (*session.new, *session.dirty, *session.deleted)
    _note(session, {row.__table__.name for row in changed})


@event.listens_for(Session, "do_orm_execute")
def _bulk_statement(state):
    """query.update() and query.delete() never flush."""
    if state.is_insert or state.is_update or state.is_delete:
        _note(state.session, {state.statement.table.name})


@event.listens_for(Session, "after_transaction_end")
def _after_transaction(session, transaction):
    # only the outermost one: a savepoint ending has not saved anything yet
    if transaction.parent is None and session.info.pop("public_cache_dirty", False):
        clear()
