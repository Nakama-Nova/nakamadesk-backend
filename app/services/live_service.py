"""
Telling open clients that something changed, so they need not wait for their next poll.

Only the name of a topic ("orders") travels; the client then reads the records through the
usual routes, which keep their own permission and place rules.

Every save that goes through a session sends a Postgres NOTIFY inside its own
transaction: Postgres delivers it only if the save commits, drops repeats, and carries it
to every API worker. One thread per worker LISTENs and wakes the streams.
SQL written as text() sends nothing; clients still poll, so they catch up.

# ponytail: commits that NOTIFY queue behind one another inside Postgres; fine for one
# business, move to a message broker if writes ever contend.
"""

import asyncio
import json
import logging
import select
import threading
import time
from typing import Any, Callable, Iterable, Optional, Set
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.db.session import engine
from app.iam import service as iam
from app.models.user import User

logger = logging.getLogger(__name__)

CHANNEL = "nakama_changes"
RECHECK_SECONDS = 25  # heartbeat, and how soon a login that ended is cut off
BATCH_SECONDS = 0.3  # one save often touches several topics
MAX_STREAMS_PER_USER = 5  # per worker: a few devices, not a loop gone wrong

# topic: (the permission needed to hear it, the tables that mean it changed)
TOPICS = {
    "orders": ("sales:order:read", ("orders", "order_items", "order_payments")),
    "sales": (
        "sales:sale:read",
        ("sales", "sale_items", "sale_payments", "sale_returns"),
    ),
    "items": ("items:item:read", ("items", "stock_levels")),
    "raw_materials": ("inventory:raw_material:read", ("raw_materials",)),
    "purchases": ("purchases:purchase:read", ("purchases", "purchase_items")),
    "attendance": ("attendance:record:read_own", ("attendance",)),
    "scans": ("scans:job:work", ("scan_jobs",)),
    "tasks": ("tasks:task:work", ("tasks", "task_events")),
}
_TOPIC_OF = {table: topic for topic, (_, tables) in TOPICS.items() for table in tables}


def allowed_topics(db: Session, user: User) -> Set[str]:
    """The topics this person may hear: those they can read somewhere."""
    out = set()
    for topic, (action, _) in TOPICS.items():
        access = iam.Access(db, user, action)
        if access.everywhere or access.places():
            out.add(topic)
    return out


# ------------------------------------------------------------------------ sending


def _notify(session: Session, tables: Iterable[str]) -> None:
    for topic in {_TOPIC_OF[t] for t in tables if t in _TOPIC_OF}:
        session.connection().execute(
            text("SELECT pg_notify(:channel, :topic)"),
            {"channel": CHANNEL, "topic": topic},
        )


@event.listens_for(Session, "after_flush")
def _after_flush(session, _context):
    changed = (*session.new, *session.dirty, *session.deleted)
    _notify(session, {row.__table__.name for row in changed})


@event.listens_for(Session, "do_orm_execute")
def _bulk_statement(state):
    """query.update() and query.delete() never flush."""
    if state.is_insert or state.is_update or state.is_delete:
        _notify(state.session, [state.statement.table.name])


# ---------------------------------------------------------------------- receiving


class Listener:
    """One open stream: the topics waiting to be sent to it."""

    def __init__(self, user_id: UUID):
        self.user_id = user_id
        self.pending: Set[str] = set()
        self.woken = asyncio.Event()
        self.loop = asyncio.get_running_loop()

    def put(self, topic: str) -> None:
        self.pending.add(topic)
        self.woken.set()


class Hub:
    def __init__(self):
        self._listeners: Set[Listener] = set()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.ready = threading.Event()

    def add(self, listener: Listener) -> None:
        with self._lock:
            self._listeners.add(listener)
            if self._thread is None:  # started by the first stream, then kept
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()

    def remove(self, listener: Listener) -> None:
        with self._lock:
            self._listeners.discard(listener)

    def listening(self, user_id: UUID) -> int:
        with self._lock:
            return sum(1 for one in self._listeners if one.user_id == user_id)

    def publish(self, topic: str) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for one in listeners:
            try:
                one.loop.call_soon_threadsafe(one.put, topic)
            except RuntimeError:  # its server loop has closed
                self.remove(one)

    def _run(self) -> None:
        missed = False
        while True:
            try:
                self._listen(missed)
            except Exception:
                logger.exception("Lost the change channel; trying again")
            missed = True
            self.ready.clear()
            time.sleep(5)

    def _listen(self, missed: bool) -> None:
        raw = engine.raw_connection()
        raw.detach()  # kept for good, so it must not count against the pool
        conn: Any = raw.dbapi_connection  # psycopg2: select() and .notifies
        try:
            conn.rollback()
            conn.autocommit = True
            conn.cursor().execute(f"LISTEN {CHANNEL}")
            self.ready.set()
            if missed:  # anything may have changed while we were deaf
                for topic in TOPICS:
                    self.publish(topic)
            while True:
                if select.select([conn], [], [], 5)[0]:
                    conn.poll()
                    while conn.notifies:
                        self.publish(conn.notifies.pop(0).payload)
        finally:
            conn.close()


hub = Hub()


def _message(name: str, topics: Iterable[str]) -> str:
    return f"event: {name}\ndata: {json.dumps({'topics': sorted(topics)})}\n\n"


async def stream(user_id: UUID, topics: Set[str], check: Callable[[], Set[str]]):
    """Server-sent events for one client. `check` returns the topics the login may still
    hear, and raises HTTPException once it has ended."""
    listener = Listener(user_id)
    hub.add(listener)
    try:
        await run_in_threadpool(hub.ready.wait, 5)
        yield _message("ready", topics)
        checked = listener.loop.time()
        while True:
            try:
                await asyncio.wait_for(listener.woken.wait(), RECHECK_SECONDS)
                await asyncio.sleep(BATCH_SECONDS)
            except asyncio.TimeoutError:
                pass
            if listener.loop.time() - checked >= RECHECK_SECONDS:
                topics = await run_in_threadpool(check)
                checked = listener.loop.time()
                yield ": ping\n\n"
            changed = listener.pending & topics
            listener.pending.clear()
            listener.woken.clear()
            if changed:
                yield _message("change", changed)
    except HTTPException:
        return
    finally:
        hub.remove(listener)
