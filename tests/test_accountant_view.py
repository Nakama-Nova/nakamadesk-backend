"""An outside accountant or CA can look at the money and change none of it."""

from app.iam import defaults
from tests.test_iam import act_as, make_user, seeded  # noqa: F401


def test_the_accountant_can_look(client, db):
    act_as(make_user(db, "accountant"))
    for path in (
        "/sales/",
        "/orders/",
        "/purchases/",
        "/expenses/",
        "/expenses/summary",
        "/reports/profit",
        "/estimates",
        "/finance/loans",
        "/payroll/summary",
        "/statutory/rates",
        "/demolition/buildings",
    ):
        assert client.get(path).status_code == 200, path


def test_and_cannot_change_anything(client, db):
    act_as(make_user(db, "accountant"))
    expense = {
        "category": "Rent",
        "amount": "10.00",
        "spent_on": "2026-12-01",
        "method": "cash",
    }
    assert client.post("/expenses/", json=expense).status_code == 403
    assert client.put("/statutory/rates", json={}).status_code in (403, 422)
    # every right the role holds is one that only looks (or asks for its own leave)
    for action in defaults.ACCOUNTANT_VIEW:
        assert action.endswith((":read", ":read_all")), action


def test_a_worker_still_cannot_see_expenses(client, db):
    act_as(make_user(db, "worker"))
    assert client.get("/expenses/").status_code == 403
