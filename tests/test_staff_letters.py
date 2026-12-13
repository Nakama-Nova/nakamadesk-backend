"""Appointment, salary certificate, salary revision, warning and the ESI/PF sheet."""

import uuid
from datetime import date

import pytest

from app.models.office import StaffDetails
from app.models.user import User


@pytest.fixture
def person(db):
    name = f"ravi_{uuid.uuid4().hex[:8]}"
    u = User(username=name, email=f"{name}@example.com", password_hash="x", full_name="Ravi Kumar", role="worker", is_active=True, joining_date=date(2025, 4, 1), pay_type="monthly", pay_amount=18000)  # fmt: skip
    db.add(u)
    db.flush()
    db.add(StaffDetails(user_id=u.id, aadhaar_last4="4321", uan="100200300400"))
    db.commit()
    return str(u.id)


@pytest.mark.parametrize(
    "path,extra,prefix",
    [
        ("appointment-letter", {}, "APL-"),
        ("salary-certificate", {"purpose": "a bank loan"}, "SAL-"),
        ("salary-revision", {"new_amount": "20000", "effective_from": "2026-04-01"}, "INC-"),
        ("warning-letter", {"incident": "Came late three days <b>running"}, "WRN-"),
        ("registration-details", {}, "REG-"),
    ],
)  # fmt: skip
def test_each_letter_is_issued_and_prints(auth_client, person, path, extra, prefix):
    r = auth_client.post(f"/letters/{path}", json={"user_id": person, **extra})
    assert r.status_code == 201, r.text
    assert r.json()["number"].startswith(prefix)
    pdf = auth_client.get(f"/letters/{r.json()['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


def test_the_sheet_keeps_only_the_last_four_of_aadhaar(auth_client, person):
    made = auth_client.post("/letters/registration-details", json={"user_id": person})
    detail = auth_client.get(f"/letters/{made.json()['id']}").json()
    assert detail["payload"]["aadhaar"] == "XXXX XXXX 4321"


def test_only_those_allowed_issue_them(manager_client, person):
    for path in ("appointment-letter", "salary-certificate", "registration-details"):
        r = manager_client.post(f"/letters/{path}", json={"user_id": person})
        assert r.status_code == 403
