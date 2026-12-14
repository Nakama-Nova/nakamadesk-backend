"""The monthly ESI sheet and PF (ECR) file."""

from datetime import date

from app.models.attendance import Attendance
from app.models.office import StaffDetails
from app.models.statutory import SalaryStructure
from app.models.user import User
from tests.test_statutory import rates_seeded  # noqa: F401


def _person(db, name, days=30, basic=15000, **numbers):
    u = User(username=name, email=f"{name}@example.com", password_hash="x", full_name=name, role="worker", is_active=True)  # fmt: skip
    db.add(u)
    db.flush()
    db.add(
        SalaryStructure(
            user_id=u.id, effective_from=date(2026, 1, 1), basic=basic, created_by=u.id
        )
    )
    if numbers:
        db.add(StaffDetails(user_id=u.id, **numbers))
    for d in range(1, days + 1):
        db.add(
            Attendance(
                user_id=u.id,
                date=date(2026, 11, d),
                status="present",
                daily_wage=0,
                recorded_by=u.id,
            )
        )
    db.commit()
    return u


def test_the_two_files_and_who_is_left_out(auth_client, db, rates_seeded):  # noqa: F811
    _person(db, "Ravi", uan="100200300400", esi_number="3112345678")
    _person(db, "Sita", days=15)  # no numbers yet
    _person(db, "=Idle", days=0, uan="100200300401", esi_number="3112345679")

    # other tests leave people behind, so look only for the three made here
    s = auth_client.get("/statutory/files?month=2026-11").json()
    assert s["esi_people"] >= 2 and s["pf_people"] >= 2
    assert "Sita" in s["missing_uan"] and "Sita" in s["missing_esi_number"]
    assert "Ravi" not in s["missing_uan"] and "=Idle" in s["no_days_marked"]

    esi = auth_client.get("/statutory/files/esi?month=2026-11")
    assert (
        esi.headers["content-disposition"] == 'attachment; filename="ESI-2026-11.csv"'
    )
    lines = esi.text.splitlines()
    assert "3112345678,Ravi,30,15000,," in lines
    assert "3112345679,'=Idle,0,0,0," in lines
    assert not any("Sita" in line for line in lines)

    ecr = auth_client.get("/statutory/files/pf?month=2026-11").text.splitlines()
    ravi = next(line for line in ecr if line.startswith("100200300400#~#")).split("#~#")
    assert ravi == ["100200300400", "Ravi", "15000", "15000", "15000", "15000", "1800", "1250", "550", "0", "0"]  # fmt: skip
    assert not any("#~#Sita#~#" in line for line in ecr)


def test_only_pay_people_see_them(sales_client):
    for path in ("/statutory/files", "/statutory/files/esi", "/statutory/files/pf"):
        assert sales_client.get(path + "?month=2026-11").status_code == 403
