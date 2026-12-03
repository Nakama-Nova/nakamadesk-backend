"""
The server keeps UTC; the business keeps Indian days. At 19:30 UTC it is already 1 a.m.
the next morning in India, and everything that asks "what day is it?" must say so:
attendance, pay, leave, letters, permits, services, budgets and the yearly numbers.

Each test freezes the clock in the 1940s, a year no other test uses.
"""

# ruff: noqa: F811 (pytest fixtures imported from other tests)
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app.finance import projector
from app.models.attendance import Attendance
from app.models.hr import Holiday, LeaveRequest, UserWage
from app.models.machine import Machine
from app.models.statutory import SalaryStructure
from app.models.user import User
from app.repositories.sqlalchemy_repo import SQLAlchemyUnitOfWork
from app.schemas.money import PayRequest
from app.schemas.user import UserCreate
from app.services import (
    auth_service,
    budget_service,
    invoice_service,
    leave_service,
    order_service,
    payroll_service,
    production_service,
    profit_service,
    wage_service,
    workforce_service,
)
from tests.test_access_readers import scan, setup_reader
from tests.test_hr import act_as, make, new_leave_type
from tests.test_letters import quotation
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_machines_tools import make_machine
from tests.test_team_checkin import at, only_my_units, staff  # noqa: F401
from tests.test_timber import receive, setup_masters

D = Decimal
BEFORE, DAY = date(1943, 3, 31), date(1943, 4, 1)
NIGHT = datetime(1943, 3, 31, 19, 30)  # 1 a.m. on 1 April in India
NEW_YEAR = datetime(1943, 12, 31, 19, 30)  # 1 a.m. on 1 January 1944 in India


def freeze(monkeypatch, stamp):
    """A server that keeps UTC, stopped at `stamp`."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            aware = stamp.replace(tzinfo=timezone.utc)
            return aware.astimezone(tz) if tz else stamp

    monkeypatch.setattr(profit_service, "datetime", Clock)
    monkeypatch.setattr(workforce_service, "datetime", Clock)


@pytest.fixture
def night(monkeypatch):
    freeze(monkeypatch, NIGHT)


@pytest.fixture
def owner(client, db):
    user = make(db, "owner")
    act_as(user)
    yield user
    from app.main import app

    app.dependency_overrides.clear()


def salaried(db, **kw):
    kw.setdefault("joining_date", BEFORE)
    return make(
        db,
        pay_type="monthly",
        pay_amount=D(30000),
        base_daily_wage=D(1000),
        created_at=NIGHT,
        paid_without_attendance=True,
        **kw,
    )


# ------------------------------------------------------------------ attendance


def test_checking_in_after_midnight_is_the_new_day(client, db, staff, night):
    _, h = staff()
    r = client.post("/attendance/me/check-in", headers=h, json=at())
    assert r.status_code == 200, r.text
    assert r.json()["date"] == str(DAY)
    assert client.get("/attendance/me/today", headers=h).json()["date"] == str(DAY)


def test_a_manager_marks_the_new_day_and_the_team_list_shows_it(
    client, db, staff, night
):
    _, boss = staff("owner")
    worker, _ = staff()
    r = client.post(
        "/attendance/mark-present",
        headers=boss,
        json={"user_id": str(worker.id), "status": "present", **at()},
    )
    assert r.status_code == 200, r.text
    assert r.json()["date"] == str(DAY)
    rows = client.get("/team/attendance", headers=boss).json()
    row = next(x for x in rows if x["user_id"] == str(worker.id))
    assert row["attendance"]["date"] == str(DAY)


def test_a_card_scan_after_midnight_marks_the_new_day(client, db, night):
    _, reader = setup_reader(client, db)
    worker = make(db)
    act_as(make(db, "owner"))
    uid = uuid.uuid4().hex[:10].upper()
    r = client.post(f"/people/users/{worker.id}/credentials/rfid", json={"uid": uid})
    assert r.status_code == 201, r.text

    assert scan(client, reader["token"], "rfid", uid).json()["result"] == "marked"

    db.expire_all()
    rows = db.query(Attendance).filter(Attendance.user_id == worker.id)
    assert [a.date for a in rows] == [DAY]


def open_row(db, user, day, check_in):
    row = Attendance(
        user_id=user.id,
        date=day,
        status="absent",
        check_in=check_in,
        daily_wage=D(700),
        recorded_by=user.id,
    )
    db.add(row)
    db.commit()
    return row


def test_a_late_shift_can_still_check_out_after_midnight(client, db, staff, night):
    worker, h = staff()
    row = open_row(db, worker, BEFORE, datetime(1943, 3, 31, 11, 30))

    assert client.get("/attendance/me/today", headers=h).json()["id"] == str(row.id)
    r = client.post("/attendance/me/check-out", headers=h, json=at())

    assert r.status_code == 200, r.text
    assert r.json()["date"] == str(BEFORE) and D(str(r.json()["total_hours"])) == 8


def test_yesterdays_forgotten_check_out_is_not_today_in_the_morning(
    client, db, staff, monkeypatch
):
    freeze(monkeypatch, datetime(1943, 4, 1, 0, 30))  # 6 a.m. in India
    worker, h = staff()
    open_row(db, worker, BEFORE, datetime(1943, 3, 31, 3, 30))

    assert client.get("/attendance/me/today", headers=h).json() is None
    r = client.post("/attendance/me/check-out", headers=h, json=at())
    assert r.status_code == 400, r.text


# ------------------------------------------------------------------------- pay


def test_a_rate_from_tomorrow_does_not_apply_yet(db, night):
    user = make(db, base_daily_wage=D(500), joining_date=date(1943, 1, 1))
    wage_service.seed_baseline(db, user)
    db.add(
        UserWage(user_id=user.id, pay_type="daily", amount=D(900), effective_from=DAY)
    )
    db.add(
        UserWage(
            user_id=user.id,
            pay_type="daily",
            amount=D(999),
            effective_from=date(1943, 4, 2),
        )
    )
    db.commit()

    wage_service.refresh_current(db, user)

    assert user.pay_amount == D(900)


def test_the_first_rate_of_someone_added_after_midnight_starts_that_day(db, night):
    user = make(db, base_daily_wage=D(500), created_at=NIGHT)
    assert wage_service.baseline_date(user) == DAY


def test_an_edit_on_the_staff_screen_takes_effect_the_indian_day(db, night):
    user = make(db, base_daily_wage=D(500), joining_date=date(1943, 1, 1))

    wage_service.record_rate_edit(db, user, user, {"base_daily_wage": D(600)}, "daily")
    db.commit()

    rows = db.query(UserWage).filter(UserWage.user_id == user.id)
    assert max(r.effective_from for r in rows) == DAY


def test_a_new_account_is_paid_from_the_indian_day(db, night):
    tag = uuid.uuid4().hex[:8]
    user = auth_service.register_user(
        db,
        UserCreate(
            username=f"new_{tag}",
            email=f"new_{tag}@example.com",
            role="worker",
            base_daily_wage=D(500),
        ),
    )
    rows = db.query(UserWage).filter(UserWage.user_id == user.id)
    assert [r.effective_from for r in rows] == [DAY]


def test_a_salary_is_earned_and_paid_up_to_the_indian_day(db, night):
    boss, user = make(db, "owner"), salaried(db)

    assert wage_service.salaried_period(db, user)["payable_days"] == 2
    with pytest.raises(Exception, match="up to today"):
        payroll_service.pay(
            db, boss, PayRequest(user_id=user.id, through=date(1943, 4, 2))
        )
    db.rollback()
    paid = payroll_service.pay(db, boss, PayRequest(user_id=user.id, through=DAY))
    assert paid.paid_on == DAY


def test_a_salary_structure_without_a_date_starts_on_the_indian_day(
    client, db, owner, night
):
    user = make(db)
    r = client.put(f"/statutory/structure/{user.id}", json={"basic": 10000})
    assert r.status_code == 200, r.text
    assert r.json()["effective_from"] == str(DAY)

    row = SalaryStructure(user_id=make(db).id, basic=D(1), created_by=owner.id)
    db.add(row)
    db.commit()
    assert row.effective_from == DAY


# ------------------------------------------------------- leaving and offboarding


def me(client, user):
    from app.core.security import create_access_token

    token = create_access_token({"sub": str(user.id)})
    return client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})


def test_the_account_goes_off_the_indian_day_after_the_last_one(client, db, night):
    gone = make(db, last_working_date=BEFORE)
    last_day = make(db, last_working_date=DAY)

    assert me(client, gone).status_code == 401
    assert me(client, last_day).status_code == 200


@pytest.mark.parametrize("last_day,active", [(BEFORE, False), (DAY, True)])
def test_offboarding_after_midnight(client, db, owner, night, last_day, active):
    person = make(db, joining_date=date(1943, 1, 1), created_at=NIGHT)

    r = client.post(
        f"/people/users/{person.id}/offboard",
        json={"last_working_date": str(last_day)},
    )

    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(User, person.id).is_active is active


def test_leave_balances_and_cancelling_use_the_indian_day(client, db, owner, night):
    person = make(db)
    kind = new_leave_type(client, yearly_days=10)
    row = LeaveRequest(
        user_id=person.id,
        leave_type_id=uuid.UUID(kind["id"]),
        from_date=DAY,
        to_date=DAY,
        days=D(1),
        status="approved",
    )
    db.add(row)
    db.commit()

    mine = leave_service.balances(db, person.id)
    assert next(b for b in mine if str(b["leave_type_id"]) == kind["id"])["used"] == 1
    with pytest.raises(Exception, match="has started"):
        leave_service.cancel(db, person, row.id)
    db.rollback()


def test_holidays_listed_for_the_staff_screen_start_with_the_indian_year(
    client, db, owner, monkeypatch
):
    freeze(monkeypatch, NEW_YEAR)
    rows = [
        Holiday(date=date(1943, 12, 31), name="old year", paid=True),
        Holiday(date=date(1944, 1, 1), name="new year", paid=True),
    ]
    db.add_all(rows)
    db.commit()
    try:
        r = client.get("/people/options")
        assert r.status_code == 200, r.text
        listed = [h["date"] for h in r.json()["holidays"]]
        assert "1944-01-01" in listed and "1943-12-31" not in listed
    finally:
        for row in rows:
            db.delete(row)
        db.commit()


# ----------------------------------------------------- papers, permits, machines


def test_a_letter_written_after_midnight_is_dated_and_numbered_that_day(
    client, people, night
):
    q = quotation(client, people["owner"]["h"])
    assert q["issued_on"] == str(DAY)
    assert q["number"].startswith("QTN-1943-44-")


@pytest.mark.parametrize("expiry,expired", [(BEFORE, True), (DAY, False)])
def test_a_permit_expires_with_the_indian_day(client_as, db, night, expiry, expired):
    c, _ = client_as("owner")
    species, grade = setup_masters(c)
    r = receive(
        c,
        species,
        grade,
        make_location(db, "Yard"),
        permit_no="P-1",
        permit_expiry=str(expiry),
    )
    assert r.status_code == 201, r.text
    assert r.json()["permit_expired"] is expired


def test_a_machine_service_is_judged_by_the_indian_day(client_as, db, night):
    c, _ = client_as("owner")
    made = make_machine(
        c, purchase_date="1942-04-01", maintenance_every_days=365, useful_life_years=10
    )
    assert made["service_due_on"] == str(DAY)
    assert made["service_overdue"] is False
    assert D(str(made["accumulated_depreciation"])) == D("10800.00")  # 12 whole months
    due = c.get("/machines/due", params={"within_days": 0}).json()
    assert made["id"] in [m["id"] for m in due]

    url = f"/machines/{made['id']}/maintenance"
    body = {"kind": "repair", "performed_on": "1943-04-02"}
    assert c.post(url, json=body).status_code == 400
    r = c.post(url, json={**body, "performed_on": str(DAY)})
    assert r.status_code == 201, r.text


def test_todays_budgets_are_the_indian_month_and_year(db, night):
    rows = budget_service.current(db)
    starts = {r.period: r.period_start for r in rows}
    assert set(starts.values()) == {DAY}


def test_an_undated_machine_is_reported_on_the_indian_day(night):
    plan = projector.plan_machine(
        Machine(id=uuid.uuid4(), tag="M-IST", purchase_cost=D(10))
    )
    assert plan.entry_date == DAY


# --------------------------------------------------------------------- numbers


def test_numbers_after_new_year_midnight_belong_to_the_new_year(db, monkeypatch):
    freeze(monkeypatch, NEW_YEAR)
    with SQLAlchemyUnitOfWork(db) as uow:
        assert order_service._generate_order_number(uow).startswith("ORD-1944-")
        assert production_service._generate_job_number(uow).startswith("JOB-1944-")
    assert invoice_service.generate_invoice_number(db).startswith("NTD-1944-")
    db.rollback()
