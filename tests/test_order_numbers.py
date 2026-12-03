"""Order numbers: never issued twice, whatever was deleted and however many at once."""

import concurrent.futures
from datetime import datetime, timezone
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.core import ratelimit
from app.core.config import settings
from app.models.order import Order
from app.repositories.sqlalchemy_repo import SQLAlchemyUnitOfWork
from app.schemas.order import OrderCreate
from app.services.order_service import create_order
from tests.test_public_api import checkout_body, make_item

ORDER = {
    "order_type": "custom",
    "items": [{"item_name": "Carved door", "quantity": 1, "unit_price": 100}],
}


@pytest.fixture(autouse=True)
def open_shop(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(settings, "DELIVERY_PINCODES", [])
    monkeypatch.setattr(settings, "PUBLIC_RATE_LIMIT", 100)
    yield
    ratelimit.reset()


def new_order(client: TestClient) -> dict:
    r = client.post("/orders/", json=ORDER)
    assert r.status_code == 201, r.text
    return r.json()


def serial(order: dict) -> int:
    return int(order["order_number"].rsplit("-", 1)[1])


def delete(client: TestClient, order: dict) -> None:
    r = client.delete(f"/orders/{order['id']}")
    assert r.status_code == 204, r.text


def test_orders_can_still_be_taken_after_an_older_one_is_deleted(
    auth_client: TestClient,
):
    _, middle, last = [new_order(auth_client) for _ in range(3)]
    delete(auth_client, middle)

    assert serial(new_order(auth_client)) == serial(last) + 1


def test_website_checkout_works_after_an_older_order_is_deleted(
    auth_client: TestClient,
):
    item = make_item(auth_client, current_stock=50)
    older = new_order(auth_client)
    new_order(auth_client)
    delete(auth_client, older)

    r = auth_client.post(
        "/public/checkout", json=checkout_body(item["slug"], phone="9812345670")
    )

    assert r.status_code == 201, r.text


def test_a_deleted_orders_number_is_not_given_to_another(auth_client: TestClient):
    gone = new_order(auth_client)
    delete(auth_client, gone)

    assert serial(new_order(auth_client)) == serial(gone) + 1


def test_numbering_carries_on_from_orders_the_counter_never_saw(
    auth_client: TestClient, db
):
    """Existing orders on the day this ships, or ones written by an older release."""
    highest = serial(new_order(auth_client)) + 500
    year = datetime.now(timezone.utc).year
    db.add(
        Order(
            order_number=f"ORD-{year}-{highest:04d}",
            order_type="custom",
            status="draft",
        )
    )
    db.commit()

    assert serial(new_order(auth_client)) == highest + 1


def test_orders_taken_at_the_same_moment_get_different_numbers(
    auth_client: TestClient,
):
    staff_id = UUID(auth_client.get("/auth/me").json()["id"])
    engine = create_engine(settings.DATABASE_URL, poolclass=NullPool)
    sessions = sessionmaker(bind=engine, autoflush=False)

    def take_order(_):
        with sessions() as session:
            uow = SQLAlchemyUnitOfWork(session)
            return create_order(uow, OrderCreate(**ORDER), staff_id).order_number

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        numbers = list(pool.map(take_order, range(24)))

    assert len(set(numbers)) == 24
