import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.models.sale import Sale
from app.models.sale_item import SaleItem


def test_pull_sync(auth_client: TestClient):
    # 1. Pull with old timestamp
    old_time = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    resp = auth_client.get("/sync/pull", params={"last_sync": old_time})
    assert resp.status_code == 200
    data = resp.json()

    assert "items" in data
    assert "sales" in data
    assert "attendance" in data
    assert "raw_materials" in data


def test_sync_push_batch_size_is_capped(auth_client: TestClient):
    """
    Regression test for issue #22: /sync/push must reject an oversized
    operations batch with a clean 422 instead of processing it unbounded.
    """
    from app.schemas.sync import MAX_SYNC_PUSH_OPERATIONS

    def make_op():
        return {
            "id": str(uuid.uuid4()),
            "entity": "item",
            "action": "update",
            "payload": {"id": str(uuid.uuid4()), "current_stock": 1},
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    oversized = {"operations": [make_op() for _ in range(MAX_SYNC_PUSH_OPERATIONS + 1)]}
    resp = auth_client.post("/sync/push", json=oversized)
    assert resp.status_code == 422

    at_limit = {"operations": [make_op() for _ in range(MAX_SYNC_PUSH_OPERATIONS)]}
    resp2 = auth_client.post("/sync/push", json=at_limit)
    assert resp2.status_code == 200


def test_sync_sale_create_persists_line_items(auth_client: TestClient, db):
    """Issue #3: a synced sale must keep its line items, and a bad product_id
    must fail only that operation."""
    customer_id = auth_client.post(
        "/customers/",
        json={"name": "Sync Buyer", "phone": str(uuid.uuid4().int % 10**10)},
    ).json()["id"]
    item_id = auth_client.post(
        "/items/",
        json={"sku": f"SI-{uuid.uuid4().hex[:6]}", "name": "Chair", "current_stock": 9},
    ).json()["id"]

    def sale_op(sale_id, product_id):
        return {
            "id": str(uuid.uuid4()),
            "entity": "sale",
            "action": "create",
            "payload": {
                "id": sale_id,
                "customer_id": customer_id,
                "items": [{"product_id": product_id, "quantity": 2, "price": 50}],
                "total_amount": 100,
                "payment_method": "cash",
            },
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    good_id, bad_id = str(uuid.uuid4()), str(uuid.uuid4())
    good, bad = sale_op(good_id, item_id), sale_op(bad_id, str(uuid.uuid4()))
    data = auth_client.post("/sync/push", json={"operations": [good, bad]}).json()

    assert [r["client_id"] for r in data["success"]] == [good["id"]]
    assert [r["client_id"] for r in data["failed"]] == [bad["id"]]

    lines = db.query(SaleItem).filter(SaleItem.sale_id == uuid.UUID(good_id)).all()
    assert len(lines) == 1 and lines[0].quantity == 2
    assert db.query(Sale).filter(Sale.id == uuid.UUID(bad_id)).first() is None


def _pulled_deletions(client):
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    body = client.get("/sync/pull", params={"last_sync": since}).json()
    return {(d["entity"], d["record_id"]) for d in body["deleted"]}


# --- Offline counter sales go through the real sales logic ------------------


def _push_sale(
    auth_client, item_id, qty, op_id=None, phone="9000000001", name="Walk-in"
):
    op_id = op_id or str(uuid.uuid4())
    body = {
        "operations": [
            {
                "id": op_id,
                "entity": "sale",
                "action": "create",
                "payload": {
                    "customer_name": name,
                    "customer_phone": phone,
                    "items": [{"product_id": item_id, "quantity": qty, "price": 100}],
                    "total_amount": 100 * qty,
                    "payment_method": "cash",
                },
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ]
    }
    resp = auth_client.post("/sync/push", json=body)
    assert resp.status_code == 200, resp.text
    return op_id, resp.json()


def _make_item(auth_client, stock):
    r = auth_client.post(
        "/items/",
        json={
            "sku": f"OFFSALE-{uuid.uuid4().hex[:8]}",
            "name": "Offline Sale Item",
            "selling_price": 100,
            "current_stock": stock,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_pushed_sale_deducts_stock_and_gets_bill_number(auth_client: TestClient):
    item_id = _make_item(auth_client, 10)
    _, data = _push_sale(auth_client, item_id, 3)
    assert len(data["success"]) == 1 and not data["failed"]

    sale = auth_client.get(f"/sales/{data['success'][0]['record_id']}").json()
    assert sale["invoice_number"].startswith("NTD-")
    assert auth_client.get(f"/items/{item_id}").json()["current_stock"] == 7


def test_pushed_sale_replay_does_not_double_deduct(auth_client: TestClient):
    item_id = _make_item(auth_client, 10)
    op_id, first = _push_sale(auth_client, item_id, 2)
    _, again = _push_sale(auth_client, item_id, 2, op_id=op_id)
    assert first["success"][0]["record_id"] == again["success"][0]["record_id"]
    assert auth_client.get(f"/items/{item_id}").json()["current_stock"] == 8


def test_pushed_sale_with_short_stock_is_recorded_not_lost(auth_client: TestClient):
    item_id = _make_item(auth_client, 1)
    _, data = _push_sale(auth_client, item_id, 3)
    assert len(data["success"]) == 1 and not data["failed"]
    assert auth_client.get(f"/items/{item_id}").json()["current_stock"] == -2


def test_pushed_sale_reuses_customer_by_phone(auth_client: TestClient):
    item_id = _make_item(auth_client, 10)
    phone = f"98{uuid.uuid4().int % 10**8:08d}"
    _, a = _push_sale(auth_client, item_id, 1, phone=phone, name="Meena")
    _, b = _push_sale(auth_client, item_id, 1, phone=phone, name="Meena")
    sale_a = auth_client.get(f"/sales/{a['success'][0]['record_id']}").json()
    sale_b = auth_client.get(f"/sales/{b['success'][0]['record_id']}").json()
    assert sale_a["customer_id"] and sale_a["customer_id"] == sale_b["customer_id"]


@pytest.mark.parametrize(
    "entity,action",
    [
        ("sale", "update"),
        ("sale", "delete"),
        ("item", "create"),
        ("item", "update"),
        ("raw_material", "update"),
        ("attendance", "create"),
        ("no_such_thing", "create"),
    ],
)
def test_only_new_bills_are_accepted(auth_client: TestClient, db, entity, action):
    """Even the owner: nothing but a new bill gets in through sync."""
    item_id = _make_item(auth_client, 10)
    _, made = _push_sale(auth_client, item_id, 1)
    bill_id = made["success"][0]["record_id"]
    total = db.get(Sale, uuid.UUID(bill_id)).total_amount

    op = {
        "id": str(uuid.uuid4()),
        "entity": entity,
        "action": action,
        "payload": {"id": bill_id, "total_amount": 1, "current_stock": 999},
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    body = auth_client.post("/sync/push", json={"operations": [op]}).json()
    assert body["success"] == []
    assert "only records new bills" in body["failed"][0]["error"]

    db.expire_all()
    assert db.get(Sale, uuid.UUID(bill_id)).total_amount == total
    assert auth_client.get(f"/items/{item_id}").json()["current_stock"] == 9


def test_a_bill_that_cannot_be_saved_says_nothing_about_the_database(
    auth_client: TestClient,
):
    """Issue #19: no driver or constraint text in the reply."""
    missing = str(uuid.uuid4())
    _, data = _push_sale(auth_client, missing, 1)
    assert data["failed"][0]["error"] == (
        "An internal error occurred while processing this operation"
    )


def test_pull_reports_deleted_rows(auth_client: TestClient):
    """Issue #24: deletions must reach other clients."""
    item_id = _make_item(auth_client, 1)
    assert auth_client.delete(f"/items/{item_id}").status_code == 200
    assert ("item", item_id) in _pulled_deletions(auth_client)
