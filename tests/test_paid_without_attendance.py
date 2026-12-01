"""An owner on a monthly salary who nobody marks present is still owed it."""

from tests.test_iam import act_as, make_user, seeded  # noqa: F401


def owed(client, user):
    rows = client.get("/payroll/summary").json()
    return next(r for r in rows if r["user_id"] == str(user.id))


def test_salary_without_attendance_is_owed_only_when_switched_on(client, db):
    owner = make_user(db, "owner")
    act_as(owner)
    edit = lambda **kw: client.patch(f"/auth/users/{owner.id}", json=kw)  # noqa: E731
    assert (
        edit(pay_type="monthly", pay_amount=18000, base_daily_wage=0).status_code == 200
    )
    assert (
        float(owed(client, owner)["owed_gross"]) == 0
    )  # nothing marked, nothing earned
    r = edit(paid_without_attendance=True)
    assert r.status_code == 200 and r.json()["paid_without_attendance"] is True
    row = owed(client, owner)
    assert float(row["owed_gross"]) > 0 and float(row["unpaid_days"]) == 0
    edit(paid_without_attendance=False)
    assert float(owed(client, owner)["owed_gross"]) == 0
