"""A buyer or supplier that something still points at is refused with a reason, not a 500."""

import uuid

import pytest

from app.models.customer_account import CustomerAccount
from app.models.order import Order
from app.models.sale import Sale
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401


def buyer(auth_client):
    made = auth_client.post("/customers/", json={"name": "Ravi Kumar"})
    assert made.status_code == 200, made.text
    return made.json()["id"]


def sale(customer_id):
    return Sale(invoice_number=uuid.uuid4().hex, customer_id=customer_id)


def order(customer_id):
    return Order(order_number=uuid.uuid4().hex, customer_id=customer_id)


def account(customer_id):
    email = f"{uuid.uuid4().hex}@example.com"
    return CustomerAccount(email=email, customer_id=customer_id)


@pytest.mark.parametrize("record", [sale, order, account])
def test_a_buyer_in_use_cannot_be_deleted(auth_client, db, record):
    cid = buyer(auth_client)
    db.add(record(cid))
    db.commit()
    r = auth_client.delete(f"/customers/{cid}")
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == (
        "Ravi Kumar has bills, orders or a website account, so this buyer cannot be "
        "deleted."
    )


def test_an_unused_buyer_can_be_deleted(auth_client):
    assert auth_client.delete(f"/customers/{buyer(auth_client)}").status_code == 200


def test_a_supplier_of_a_timber_lot_cannot_be_deleted(auth_client, db):
    sup = auth_client.post("/suppliers/", json={"name": "Log Depot"}).json()
    species = auth_client.post(
        "/timber/species", json={"name": f"Sal {uuid.uuid4().hex[:6]}"}
    )
    assert species.status_code in (200, 201), species.text
    yard = make_location(db, "Yard")
    lot = auth_client.post(
        "/timber/lots",
        json={
            "species_id": species.json()["id"],
            "place_id": str(yard.id),
            "supplier_id": sup["id"],
            "form": "log",
            "length_ft": 10,
            "girth_in": 48,
            "pieces": 1,
        },
    )
    assert lot.status_code in (200, 201), lot.text
    r = auth_client.delete(f"/suppliers/{sup['id']}")
    assert r.status_code == 409, r.text
    assert "timber lots" in r.json()["detail"]
