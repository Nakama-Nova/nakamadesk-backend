"""Money owed to suppliers: part payments, voiding, and what reaches the accounts."""

from datetime import datetime, timezone

from app.finance import projector
from app.models.purchase import Purchase
from app.models.supplier import Supplier


def _purchase(db, total=1000, status="confirmed", payment_status="pending"):
    supplier = Supplier(name="Coorg Timber", phone="9876543210")
    db.add(supplier)
    db.flush()
    p = Purchase(supplier_id=supplier.id, total_amount=total, status=status, payment_status=payment_status, purchase_date=datetime.now(timezone.utc))  # fmt: skip
    db.add(p)
    db.commit()
    return p


def _owed(client, supplier_id):
    rows = client.get("/purchases/dues").json()
    return next((r["owed"] for r in rows if r["supplier_id"] == str(supplier_id)), None)


def test_part_payments_void_and_the_balance(auth_client, db):
    p = _purchase(db)

    def pay(amount):
        body = {"amount": amount, "method": "upi"}
        return auth_client.post(f"/purchases/{p.id}/payments", json=body)

    first = pay("400")
    assert first.status_code == 201, first.text
    assert _owed(auth_client, p.supplier_id) == "600.00"
    assert pay("700").status_code == 422  # more than is owed
    assert pay("600").status_code == 201
    assert _owed(auth_client, p.supplier_id) is None
    db.refresh(p)
    assert p.payment_status == "paid"

    void = auth_client.post(f"/purchases/payments/{first.json()['id']}/void", json={"reason": "typed twice"})  # fmt: skip
    assert void.status_code == 200, void.text
    assert _owed(auth_client, p.supplier_id) == "400.00"
    db.refresh(p)
    assert p.payment_status == "partial"


def test_old_paid_marks_and_unconfirmed_bills(auth_client, db):
    paid = _purchase(db, payment_status="paid")
    pending = _purchase(db, status="pending")
    assert _owed(auth_client, paid.supplier_id) is None
    assert _owed(auth_client, pending.supplier_id) is None
    r = auth_client.post(f"/purchases/{pending.id}/payments", json={"amount": "10"})
    assert r.status_code == 409


def test_an_entered_payment_replaces_the_guessed_one(auth_client, db):
    p = _purchase(db)
    auth_client.post(f"/purchases/{p.id}/payments", json={"amount": "250"})
    db.refresh(p)
    assert projector.plan_purchase_payment(p) is None
    plan = projector.plan_supplier_payment(p.payments[0], p)
    assert [(line["account"], line.get("debit") or line.get("credit")) for line in plan.lines] == [("2000", 250), ("1000", 250)]  # fmt: skip


def test_sales_can_look_but_not_pay(sales_client, db):
    p = _purchase(db)
    assert sales_client.get("/purchases/dues").status_code == 200
    r = sales_client.post(f"/purchases/{p.id}/payments", json={"amount": "10"})
    assert r.status_code == 403
