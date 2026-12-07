"""
GET /events: a signed-in client keeps one connection open and is told which lists changed.
Only names travel on it; the client reads the records through the usual routes.

The stream never ends by itself, so these tests run a real server (TestClient would wait
for the whole body).
"""

import json
import select
import threading
import time
import uuid
from contextlib import contextmanager

import httpx
import pytest
import uvicorn

from app.core.security import create_access_token
from app.main import app
from app.models.raw_material import RawMaterial
from app.models.user import User
from app.services import live_service
from tests.conftest import engine


def make_user(db, role="owner"):
    uid = uuid.uuid4().hex[:8]
    user = User(
        username=f"live_{uid}",
        email=f"live_{uid}@example.com",
        password_hash="x",
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def bearer(user):
    token = create_access_token({"sub": str(user.id), "tv": user.token_version or 0})
    return {"Authorization": f"Bearer {token}"}


def material(db):
    row = RawMaterial(name=f"Teak {uuid.uuid4().hex[:8]}", unit="cft")
    db.add(row)
    db.commit()
    return row


# ------------------------------------------------------------------ what is sent


@pytest.fixture
def heard():
    """Listens on the database itself; call it to get the topics sent so far."""
    raw = engine.raw_connection()
    raw.detach()
    conn = raw.dbapi_connection
    conn.rollback()
    conn.autocommit = True
    conn.cursor().execute(f"LISTEN {live_service.CHANNEL}")

    def read():
        topics = []
        while select.select([conn], [], [], 0.5)[0]:
            conn.poll()
            while conn.notifies:
                topics.append(conn.notifies.pop(0).payload)
        return topics

    yield read
    conn.close()


def test_a_saved_change_names_its_topic_once(db, heard):
    db.add_all(
        [RawMaterial(name=f"Sal {uuid.uuid4().hex}", unit="cft") for _ in range(3)]
    )
    db.commit()

    assert heard() == ["raw_materials"]


def test_nothing_is_sent_for_a_change_that_was_rolled_back(db, heard):
    db.add(RawMaterial(name=f"Sal {uuid.uuid4().hex}", unit="cft"))
    db.flush()
    db.rollback()

    assert heard() == []


def test_a_bulk_update_is_sent_too(db, heard):
    row = material(db)
    heard()

    db.query(RawMaterial).filter(RawMaterial.id == row.id).update({"unit": "sqft"})
    db.commit()

    assert heard() == ["raw_materials"]


def test_tables_nobody_listens_for_send_nothing(db, heard):
    make_user(db)

    assert heard() == []


def test_a_role_hears_only_what_it_may_read(db):
    owner = live_service.allowed_topics(db, make_user(db, "owner"))
    worker = live_service.allowed_topics(db, make_user(db, "worker"))

    assert owner == set(live_service.TOPICS)
    assert "purchases" not in worker and "sales" not in worker


# ------------------------------------------------------------------ the stream


def test_the_stream_needs_a_login(client):
    assert client.get("/events").status_code == 401


@pytest.fixture(scope="module")
def server():
    config = uvicorn.Config(
        app, host="127.0.0.1", port=0, log_level="warning", timeout_graceful_shutdown=1
    )
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not srv.started and time.time() < deadline:
        time.sleep(0.02)
    port = srv.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(10)


@contextmanager
def stream(server, user):
    """Opens the stream; yields a function that reads the next (event, data)."""
    with httpx.stream(
        "GET", f"{server}/events", headers=bearer(user), timeout=10
    ) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = response.iter_lines()

        def read():
            event = None
            for line in lines:
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    return event, json.loads(line[6:])
            return None  # the server ended the stream

        yield read


def eventually(check):
    deadline = time.time() + 5
    while not check() and time.time() < deadline:
        time.sleep(0.05)
    return check()


def test_a_client_is_told_when_something_changes(server, db):
    owner = make_user(db)
    with stream(server, owner) as read:
        event, data = read()
        assert event == "ready" and "raw_materials" in data["topics"]

        material(db)

        assert read() == ("change", {"topics": ["raw_materials"]})
    assert eventually(lambda: not live_service.hub.listening(owner.id))


def test_a_change_the_role_may_not_read_is_not_passed_on(server, db):
    worker = make_user(db, "worker")
    with stream(server, worker) as read:
        read()
        live_service.hub.publish("purchases")
        live_service.hub.publish("attendance")

        assert read() == ("change", {"topics": ["attendance"]})


def test_the_stream_ends_when_the_account_is_switched_off(server, db, monkeypatch):
    monkeypatch.setattr(live_service, "RECHECK_SECONDS", 0.2)
    user = make_user(db)
    with stream(server, user) as read:
        read()
        user.is_active = False
        db.commit()

        assert read() is None


def test_one_person_cannot_hold_endless_streams(server, db, monkeypatch):
    monkeypatch.setattr(live_service, "MAX_STREAMS_PER_USER", 1)
    user = make_user(db)
    with stream(server, user) as read:
        read()

        extra = httpx.get(f"{server}/events", headers=bearer(user), timeout=10)

    assert extra.status_code == 429
