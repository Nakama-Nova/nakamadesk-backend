"""Who may cancel and delete, what is left alone, 90 days of activity, and optional paging."""

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.core import activity
from app.models.activity import ActivityLog
from app.models.audit_log import AuditLog
from app.models.bom import BillOfMaterials
from app.models.design import Design, DesignProduct
from app.models.item import Item
from app.models.product_asset import ProductAsset
from app.models.raw_material import RawMaterial
from app.models.restoration import RestorationProject
from tests.test_demolition import building
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_machines_tools import make_machine

TODAY = date.today().isoformat()
WHY = {"reason": "entered twice"}


def uid():
    return uuid.uuid4().hex[:8]


def material(db, stock="100"):
    m = RawMaterial(name=f"Teak {uid()}", unit="cft", stock=Decimal(stock))
    db.add(m)
    db.commit()
    return m


def item(db, **over):
    i = Item(sku=f"CA-{uid()}", name="Door", selling_price=100, **over)
    db.add(i)
    db.commit()
    return i


def purchase(c, db):
    line = {"raw_material_id": str(material(db).id), "quantity": 1, "unit_price": 10}
    r = c.post(
        "/purchases/", json={"purchase_type": "purchase_voucher", "items": [line]}
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_a_pending_purchase_is_cancelled_by_the_manager_but_not_sales(client_as, db):
    c, _ = client_as("owner")
    p = purchase(c, db)
    c, _ = client_as("sales")
    assert c.post(f"/purchases/{p['id']}/cancel", json=WHY).status_code == 403
    c, _ = client_as("manager")
    r = c.post(f"/purchases/{p['id']}/cancel", json=WHY)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert "entered twice" in r.json()["notes"]
    assert c.post(f"/purchases/{p['id']}/cancel", json=WHY).status_code == 409
    assert c.patch(f"/purchases/{p['id']}/confirm").status_code == 400


def test_cancelling_a_started_job_puts_the_material_back(client_as, db):
    c, _ = client_as("manager")
    wood, product = material(db), item(db)
    db.add(
        BillOfMaterials(
            item_id=product.id, material_id=wood.id, required_qty=Decimal(4)
        )
    )
    db.commit()
    r = c.post(
        "/production/jobs", json={"item_id": str(product.id), "target_quantity": 2}
    )
    assert r.status_code == 201, r.text
    job = r.json()["id"]
    assert c.patch(f"/production/jobs/{job}/start").status_code == 200
    db.refresh(wood)
    assert wood.stock == Decimal(92)

    c, _ = client_as("achari")
    assert c.post(f"/production/jobs/{job}/cancel", json=WHY).status_code == 403
    c, _ = client_as("manager")
    assert (
        c.post(f"/production/jobs/{job}/cancel", json={"reason": ""}).status_code == 422
    )
    r = c.post(f"/production/jobs/{job}/cancel", json=WHY)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    db.refresh(wood)
    assert wood.stock == Decimal(100)
    assert c.post(f"/production/jobs/{job}/cancel", json=WHY).status_code == 409
    db.refresh(wood)
    assert wood.stock == Decimal(100)  # never returned twice


def test_only_an_unused_design_or_restoration_is_deleted_and_only_by_the_owner(
    client_as, db
):
    used, free = (
        Design(sku=f"DES-{uid()}", name="Used"),
        Design(sku=f"DES-{uid()}", name="Free"),
    )
    project = RestorationProject(title="Door", temple_name="T")
    busy = RestorationProject(title="Wall", temple_name="T")
    db.add_all([used, free, project, busy])
    db.flush()
    db.add(DesignProduct(design_id=used.id, item_id=item(db).id))
    used.restoration_id = busy.id
    db.commit()
    ids = used.id, free.id, project.id, busy.id

    c, _ = client_as("artisan")
    assert c.delete(f"/designs/{ids[1]}").status_code == 403
    assert c.delete(f"/restorations/{ids[2]}").status_code == 403
    c, _ = client_as("owner")
    assert c.delete(f"/designs/{ids[0]}").status_code == 409
    assert c.delete(f"/restorations/{ids[3]}").status_code == 409
    assert c.delete(f"/designs/{ids[1]}").status_code == 204
    assert c.delete(f"/restorations/{ids[2]}").status_code == 204
    assert c.delete(f"/restorations/{ids[2]}").status_code == 404


def test_only_an_empty_demolition_building_is_deleted(client_as, db):
    c, _ = client_as("owner")
    yard = make_location(db, "Yard")
    empty, busy = building(c, yard), building(c, yard)
    due = {"due_date": TODAY, "amount": "10"}
    assert (
        c.post(f"/demolition/buildings/{busy['id']}/dues", json=due).status_code == 201
    )
    c, _ = client_as("manager")
    assert c.delete(f"/demolition/buildings/{empty['id']}").status_code == 403
    c, _ = client_as("owner")
    assert c.delete(f"/demolition/buildings/{busy['id']}").status_code == 409
    assert c.delete(f"/demolition/buildings/{empty['id']}").status_code == 204


def test_a_maintenance_entry_is_corrected(client_as, db):
    c, _ = client_as("owner")
    m, other = make_machine(c), make_machine(c)
    body = {"kind": "repair", "performed_on": TODAY, "cost": "500.00"}
    entry = c.post(f"/machines/{m['id']}/maintenance", json=body).json()
    path = f"/machines/{m['id']}/maintenance/{entry['id']}"
    r = c.put(path, json={**body, "cost": "450.00"})
    assert r.status_code == 200, r.text
    assert r.json()["cost"] == "450.00"
    wrong = f"/machines/{other['id']}/maintenance/{entry['id']}"
    assert c.put(wrong, json=body).status_code == 404
    c, _ = client_as("sales")
    assert c.put(path, json=body).status_code == 403


def test_a_private_file_is_not_given_to_just_anyone(client_as, db):
    product = item(db)
    asset = ProductAsset(
        item_id=product.id,
        kind="scan",
        storage_key=f"k/{uid()}.stl",
        content_type="model/stl",
        bytes=1,
        storage="s3",
        visibility="private",
    )
    db.add(asset)
    db.commit()
    path = f"/items/{product.id}/assets/{asset.id}/download"
    c, _ = client_as("sales")
    assert c.get(path, follow_redirects=False).status_code == 403
    c, _ = client_as("artisan")  # not a sculpture: not theirs to see
    assert c.get(path, follow_redirects=False).status_code == 404
    c, _ = client_as("manager")  # allowed; there is no file store under test
    assert c.get(path, follow_redirects=False).status_code in (302, 307, 503)


def test_activity_older_than_90_days_goes_and_nothing_else(db):
    now = datetime.now(timezone.utc)
    marker = uid()

    def line(days):
        return ActivityLog(
            at=now - timedelta(days=days),
            who=marker,
            action="x",
            method="POST",
            path="/x",
            status=200,
        )

    old_audit = AuditLog(
        table_name=marker,
        row_id="1",
        action="UPDATE",
        timestamp=now - timedelta(days=400),
    )
    db.add_all([line(0), line(89), line(91), line(400), old_audit])
    db.commit()
    assert activity.prune(db, now) >= 2
    kept = db.query(ActivityLog).filter(ActivityLog.who == marker).all()
    assert sorted((now - r.at).days for r in kept) == [0, 89]
    assert db.query(AuditLog).filter(AuditLog.table_name == marker).count() == 1


def test_lists_are_whole_unless_a_page_is_asked_for(client_as, db):
    c, _ = client_as("owner")
    for n in range(3):
        r = c.post("/suppliers/", json={"name": f"Pg {n} {uid()}"})
        assert r.status_code == 201, r.text
        body = {"amount": "10", "category": "paging", "spent_on": TODAY}
        r = c.post("/expenses/", json=body)
        assert r.status_code == 201, r.text
        db.add(Design(sku=f"DES-{uid()}", name=f"paging {n}"))
    db.commit()
    for path in ("/suppliers/", "/expenses/", "/designs"):
        whole = [r["id"] for r in c.get(path).json()]
        assert len(whole) >= 3
        first = c.get(path, params={"limit": 2}).json()
        rest = c.get(path, params={"offset": 2}).json()
        assert [r["id"] for r in first + rest] == whole, path
        assert c.get(path, params={"limit": 0}).status_code == 422
    for path in (
        "/restorations",
        "/leave/requests",
        "/payroll/work-entries",
        "/payroll/payments",
        "/wages/pending",
        "/demolition/buildings",
        "/demolition/for-sale",
        "/comments",
        "/public/comments",
        "/scans",
        "/labour/payments",
    ):
        r = c.get(path, params={"limit": 1, "offset": 0})
        assert r.status_code == 200, (path, r.text)
        assert len(r.json()) <= 1, path
