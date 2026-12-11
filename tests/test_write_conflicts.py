"""A write that loses to another one answers 409, and no write waits for a lock for ever."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import session as app_session
from app.main import app
from app.models.item import Item
from tests.conftest import TestingSessionLocal


@pytest.fixture
def call():
    """Run a function inside a throwaway route and return the response."""

    def run(work):
        path = f"/_test/{uuid.uuid4().hex}"
        app.add_api_route(path, work, methods=["POST"])
        try:
            return TestClient(app, raise_server_exceptions=False).post(path)
        finally:
            app.router.routes.pop()

    return run


def _item(db):
    item = Item(sku=f"W-{uuid.uuid4().hex[:8]}", name="Stool", current_stock=5)
    db.add(item)
    db.commit()
    return item.id


def test_two_edits_of_one_item_give_409(call, db):
    item_id = _item(db)

    def work():
        with TestingSessionLocal() as mine, TestingSessionLocal() as theirs:
            a, b = mine.get(Item, item_id), theirs.get(Item, item_id)
            b.current_stock = 4
            theirs.commit()
            a.current_stock = 3
            mine.commit()

    response = call(work)
    assert response.status_code == 409
    assert "try again" in response.json()["detail"]


def test_waiting_too_long_for_a_row_gives_409(call, db):
    item_id = _item(db)
    lock = text("SELECT id FROM items WHERE id = :id FOR UPDATE")

    def work():
        with TestingSessionLocal() as holder, TestingSessionLocal() as waiter:
            holder.execute(lock, {"id": item_id})
            waiter.execute(text("SET LOCAL lock_timeout = '100ms'"))
            waiter.execute(lock, {"id": item_id})

    assert call(work).status_code == 409


def test_other_database_errors_stay_500(call):
    def work():
        with TestingSessionLocal() as db:
            db.execute(text("SET LOCAL statement_timeout = '10ms'"))
            db.execute(text("SELECT pg_sleep(1)"))

    assert call(work).status_code == 500


def test_the_app_never_waits_for_a_lock_for_ever():
    with app_session.engine.connect() as conn:
        assert conn.execute(text("SHOW lock_timeout")).scalar() == "10s"
