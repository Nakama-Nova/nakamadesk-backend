"""Only the owner voids a pay-out or advance; what it covered is owed again and the books
reverse it."""

from decimal import Decimal

from app.finance import projector
from app.models.daily_wage import DailyWage
from app.models.payroll import PayrollPayment, WorkerAdvance
from tests.test_money import D, staff, work_day  # noqa: F401

WHY = {"reason": "wrong person"}


def test_voiding_a_pay_out_puts_everything_back(client_as, db, staff):  # noqa: F811
    from datetime import date

    work_day(db, staff, date(2003, 4, 1))
    work_day(db, staff, date(2003, 4, 2))
    uid = str(staff.id)
    c, owner = client_as("owner")
    give = {"user_id": uid, "given_on": "2003-04-01", "amount": "500"}
    advance = c.post("/payroll/advances", json=give).json()
    first = c.post(
        "/payroll/pay",
        json={"user_id": uid, "through": "2003-04-01", "deduction": "200"},
    )
    assert first.status_code == 201, first.text
    first = first.json()
    second = c.post("/payroll/pay", json={"user_id": uid, "through": "2003-04-02"})
    second = second.json()
    path = f"/payroll/payments/{first['id']}/void"

    c, _ = client_as("manager")
    assert c.post(path, json=WHY).status_code == 403
    assert (
        c.post(f"/payroll/advances/{advance['id']}/void", json=WHY).status_code == 403
    )

    c, _ = client_as("owner")
    assert c.post(path, json=WHY).status_code == 409  # the later one first
    taken = db.query(WorkerAdvance).filter(WorkerAdvance.payment_id.isnot(None))
    taken = taken.filter(WorkerAdvance.user_id == staff.id).one()
    assert c.post(f"/payroll/advances/{taken.id}/void", json=WHY).status_code == 409
    # 200 of the 500 has come back, so the advance cannot be voided yet
    assert (
        c.post(f"/payroll/advances/{advance['id']}/void", json=WHY).status_code == 409
    )

    slip = c.get(f"/payroll/payments/{first['id']}/payslip.pdf")
    assert slip.status_code == 200, slip.text
    row = db.get(PayrollPayment, first["id"])
    assert projector.plan_payout(row) is not None

    assert c.post(f"/payroll/payments/{second['id']}/void", json=WHY).status_code == 200
    r = c.post(path, json=WHY)
    assert r.status_code == 200, r.text
    assert r.json()["void_reason"] == "wrong person"
    assert c.post(path, json=WHY).status_code == 409
    assert c.get(f"/payroll/payments/{first['id']}/payslip.pdf").status_code == 409

    db.expire_all()
    wages = [w for w in db.query(DailyWage).all() if w.attendance.user_id == staff.id]
    assert [(w.payment_status, w.payment_id) for w in wages] == [("pending", None)] * 2
    assert projector.plan_payout(db.get(PayrollPayment, first["id"])) is None
    assert c.get(f"/payroll/payments?user_id={uid}").json() == []
    kept = c.get(f"/payroll/payments?user_id={uid}&include_voided=true").json()
    assert len(kept) == 2
    ledger = c.get(f"/payroll/advances/{uid}").json()
    assert D(ledger["balance"]) == Decimal(500) and len(ledger["entries"]) == 1

    r = c.post(f"/payroll/advances/{advance['id']}/void", json=WHY)
    assert r.status_code == 200, r.text
    assert D(c.get(f"/payroll/advances/{uid}").json()["balance"]) == 0
    assert projector.plan_staff_advance(db.get(WorkerAdvance, advance["id"])) is None

    again = c.post("/payroll/pay", json={"user_id": uid, "through": "2003-04-02"})
    assert again.status_code == 201, again.text
    assert D(again.json()["gross_daily"]) == Decimal(1600)


def test_a_posted_pay_out_is_reversed_in_the_books(client_as, db, staff):  # noqa: F811
    from datetime import date

    from app.finance import service
    from app.finance.models import FinanceEntry

    service.ensure_chart(db)
    db.commit()
    work_day(db, staff, date(2004, 5, 3))
    c, owner = client_as("owner")
    paid = c.post(
        "/payroll/pay", json={"user_id": str(staff.id), "through": "2004-05-03"}
    ).json()
    window = dict(date_from=date.fromisoformat(paid["paid_on"]), date_to=None)

    def entries():
        return (
            db.query(FinanceEntry.kind)
            .filter(FinanceEntry.source_id == paid["id"])
            .all()
        )

    projector.project(db, owner.id, **window)
    assert [k for (k,) in entries()] == ["posting"]
    assert c.post(f"/payroll/payments/{paid['id']}/void", json=WHY).status_code == 200
    projector.project(db, owner.id, **window)
    assert sorted(k for (k,) in entries()) == ["posting", "reversal"]
