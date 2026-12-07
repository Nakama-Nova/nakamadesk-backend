"""Period comparison, product earnings, customer value and stock cover.

The database is shared by the whole run, so each test either looks only at its own rows or
moves its bills to a period nothing else uses."""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.models.item import Item
from app.models.sale import Sale


def _item(client, db, *, stock=50, price=1000, cost=400, age_days=0, **extra):
    sku = f"INS-{uuid.uuid4().hex[:8]}"
    payload = {
        "sku": sku,
        "name": sku,
        "selling_price": price,
        "production_cost": cost,
        "current_stock": stock,
        "gst_percent": 0,
        **extra,
    }
    res = client.post("/items/", json=payload)
    assert res.status_code in (200, 201), res.text
    item_id = res.json()["id"]
    if age_days:
        db.get(Item, uuid.UUID(item_id)).created_at = _ago(age_days)
        db.commit()
    return item_id


def _ago(days):
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)


def _sell(client, db, item_id, qty, *, on=None, **extra):
    res = client.post(
        "/sales/", json={"items": [{"item_id": item_id, "quantity": qty}], **extra}
    )
    assert res.status_code in (200, 201), res.text
    sale = res.json()
    if on:
        db.get(Sale, uuid.UUID(sale["id"])).created_at = on
        db.commit()
    return sale


def _return(client, sale, qty):
    line = client.get(f"/sales/{sale['id']}/items").json()[0]
    res = client.post(
        f"/sales/{sale['id']}/returns",
        json={
            "items": [{"sale_item_id": line["id"], "quantity": qty}],
            "reason": "damaged",
            "refund_method": "cash",
            "restock": True,
        },
    )
    assert res.status_code in (200, 201), res.text


def _row(rows, key, value):
    return next(r for r in rows if r[key] == value)


def test_compare_with_the_period_before(auth_client: TestClient, db):
    item = _item(auth_client, db)
    _sell(auth_client, db, item, 1, on=datetime(1971, 3, 5, 6))  # before
    _sell(auth_client, db, item, 3, on=datetime(1971, 3, 15, 6))  # now

    res = auth_client.get("/reports/compare?start_date=1971-03-11&end_date=1971-03-20")

    assert res.status_code == 200, res.text
    data = res.json()
    assert (data["previous_start"], data["previous_end"]) == (
        "1971-03-01",
        "1971-03-10",
    )
    assert float(data["current"]["revenue"]) == 3000
    assert float(data["previous"]["revenue"]) == 1000
    assert data["current"]["orders"] == 1
    assert float(data["current"]["average_bill"]) == 3000
    assert float(data["change_pct"]["revenue"]) == 200
    assert float(data["change_pct"]["orders"]) == 0


def test_compare_has_no_percentage_over_nothing(auth_client: TestClient):
    res = auth_client.get("/reports/compare?start_date=1969-01-01&end_date=1969-01-31")
    assert res.json()["change_pct"]["revenue"] is None


def test_a_period_that_ends_before_it_starts_is_refused(auth_client: TestClient):
    for path in ("compare", "product-earnings", "customers", "top-products"):
        res = auth_client.get(
            f"/reports/{path}?start_date=1971-02-01&end_date=1971-01-01"
        )
        assert res.status_code == 422, path


def test_product_earnings_after_discount_and_returns(auth_client: TestClient, db):
    item = _item(auth_client, db)
    sale = _sell(auth_client, db, item, 4, discount=400, on=datetime(1972, 5, 5, 6))
    _return(auth_client, sale, 1)
    window = f"start_date=1972-05-01&end_date={datetime.now().date() + timedelta(1)}"

    rows = auth_client.get(f"/reports/product-earnings?{window}&limit=500").json()

    row = _row(rows, "item_id", item)
    assert row["quantity_sold"] == 3
    assert float(row["revenue"]) == 2700  # 3600 billed, a quarter refunded
    assert float(row["cost"]) == 1200
    assert float(row["earned"]) == 1500
    assert float(row["margin_pct"]) == 55.56


def test_product_earnings_leave_out_igst(auth_client: TestClient, db, shop_gstin):
    shop_gstin("29ABCDE1234F1Z5")  # Karnataka; the goods go to Tamil Nadu
    item = _item(auth_client, db, gst_percent=18)
    _sell(auth_client, db, item, 1, place_of_supply="33", on=datetime(1974, 6, 5, 6))

    rows = auth_client.get(
        "/reports/product-earnings?start_date=1974-06-01&end_date=1974-06-30"
    ).json()

    assert float(_row(rows, "item_id", item)["revenue"]) == 1000


def test_product_without_a_cost_has_no_earnings_figure(auth_client: TestClient, db):
    item = _item(auth_client, db, cost=0)
    _sell(auth_client, db, item, 1, on=datetime(1973, 1, 5, 6))

    rows = auth_client.get(
        "/reports/product-earnings?start_date=1973-01-01&end_date=1973-01-31"
    ).json()

    row = _row(rows, "item_id", item)
    assert row["cost"] is None and row["earned"] is None and row["margin_pct"] is None


def test_top_products_can_be_asked_for_a_period(auth_client: TestClient, db):
    item = _item(auth_client, db)
    _sell(auth_client, db, item, 2, on=datetime(1974, 1, 5, 6))
    _sell(auth_client, db, item, 5)

    rows = auth_client.get(
        "/reports/top-products?start_date=1974-01-01&end_date=1974-01-31"
    ).json()

    assert [(r["item_id"], r["quantity_sold"]) for r in rows] == [(item, 2)]


def test_best_and_quiet_customers(auth_client: TestClient, db):
    item = _item(auth_client, db)
    gone, here = (
        auth_client.post("/customers/", json={"name": n}).json()["id"]
        for n in ("Gone Quiet", "Still Here")
    )
    _sell(auth_client, db, item, 5, customer_id=gone, on=_ago(200))
    back = _sell(auth_client, db, item, 2, customer_id=here)
    _return(auth_client, back, 1)

    data = auth_client.get("/reports/customers?quiet_days=90&limit=500").json()

    best = _row(data["top"], "customer_id", here)
    assert (best["bills"], float(best["spent"])) == (1, 1000)
    quiet = _row(data["quiet"], "customer_id", gone)
    assert float(quiet["spent"]) == 5000
    assert 199 <= quiet["days_since_last"] <= 201
    assert here not in [r["customer_id"] for r in data["quiet"]]


def test_walk_in_bills_are_counted_apart(auth_client: TestClient, db):
    item = _item(auth_client, db)
    _sell(auth_client, db, item, 2, on=datetime(1975, 1, 5, 6))

    data = auth_client.get(
        "/reports/customers?start_date=1975-01-01&end_date=1975-01-31"
    ).json()

    assert data["top"] == []
    assert data["walk_in"]["bills"] == 1
    assert float(data["walk_in"]["spent"]) == 2000


def test_stock_cover_says_how_long_stock_will_last(auth_client: TestClient, db):
    fast = _item(auth_client, db, stock=30, age_days=400)
    slow = _item(auth_client, db, stock=100, age_days=400)
    unsold = _item(auth_client, db, stock=5, age_days=400)
    _sell(auth_client, db, fast, 18)  # 12 left, 18 in 90 days
    _sell(auth_client, db, slow, 9)

    rows = auth_client.get("/reports/stock-cover?window_days=90&limit=500").json()

    row = _row(rows, "item_id", fast)
    assert (row["free_stock"], row["sold_in_window"], row["days_left"]) == (12, 18, 60)
    ids = [r["item_id"] for r in rows]
    assert ids.index(fast) < ids.index(slow)
    assert unsold not in ids


def test_a_new_product_is_rated_over_its_own_age(auth_client: TestClient, db):
    item = _item(auth_client, db, stock=40, age_days=19)  # on sale for 20 days
    _sell(auth_client, db, item, 20)

    rows = auth_client.get("/reports/stock-cover?window_days=90&limit=500").json()

    assert _row(rows, "item_id", item)["days_left"] == 20


def test_insights_are_not_for_workers(worker_client: TestClient):
    for path in ("compare", "product-earnings", "customers", "stock-cover"):
        assert worker_client.get(f"/reports/{path}").status_code == 403, path
