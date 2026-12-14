"""The papers for someone leaving: resignation acceptance, exit checklist, settlement."""

from datetime import date
from decimal import Decimal

import pytest

from tests.test_hr import act_as, make, mark
from tests.test_hr_documents import pdf, ready_staff


@pytest.fixture
def owner(client, db):
    user = make(db, "owner")
    act_as(user)
    return user


def payload(client, letter):
    return client.get(f"/letters/{letter['id']}").json()["payload"]


def offboard(client, staff, day="2026-03-31"):
    resp = client.post(
        f"/people/users/{staff.id}/offboard", json={"last_working_date": day}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def worked(client, staff, bonus="300", advance="200"):
    """Two days (800 + 400) and a bonus not yet paid, with an advance outstanding."""
    mark(client, staff, date(2026, 3, 2), "present", "800")
    mark(client, staff, date(2026, 3, 3), "half-day", "800")
    client.post(
        "/payroll/work-entries",
        json={
            "user_id": str(staff.id),
            "work_date": "2026-03-02",
            "kind": "bonus",
            "description": "Leave encashment",
            "rate": bonus,
        },
    )
    client.post(
        "/payroll/advances",
        json={"user_id": str(staff.id), "given_on": "2026-03-01", "amount": advance},
    )


# ------------------------------------------------------- resignation acceptance
def test_resignation_is_accepted_before_the_person_is_offboarded(client, db, owner):
    staff = ready_staff(db)
    resp = client.post(
        "/letters/resignation-acceptance",
        json={
            "user_id": str(staff.id),
            "resigned_on": "2026-03-01",
            "last_working_date": "2026-03-31",
        },
    )
    assert resp.status_code == 201, resp.text
    letter = resp.json()
    assert letter["number"].startswith("RSA-")
    body = payload(client, letter)
    assert body["resigned_on"] == "2026-03-01"
    assert body["last_working_date"] == "2026-03-31"
    pdf(client.get(f"/letters/{letter['id']}/pdf"))
    db.refresh(staff)
    assert staff.last_working_date is None  # a letter only


def test_resignation_uses_the_recorded_last_day(client, db, owner):
    staff = ready_staff(db)
    ask = {"user_id": str(staff.id), "resigned_on": "2026-03-01"}
    none_yet = client.post("/letters/resignation-acceptance", json=ask)
    assert none_yet.status_code == 422
    offboard(client, staff)
    resp = client.post("/letters/resignation-acceptance", json=ask)
    assert resp.status_code == 201, resp.text
    assert payload(client, resp.json())["last_working_date"] == "2026-03-31"


def test_last_day_cannot_be_before_the_resignation(client, db, owner):
    staff = ready_staff(db)
    resp = client.post(
        "/letters/resignation-acceptance",
        json={
            "user_id": str(staff.id),
            "resigned_on": "2026-03-20",
            "last_working_date": "2026-03-10",
        },
    )
    assert resp.status_code == 422


# -------------------------------------------------------------- exit checklist
def test_exit_checklist_has_the_usual_items_or_the_ones_given(client, db, owner):
    staff = ready_staff(db)
    usual = client.post("/letters/exit-checklist", json={"user_id": str(staff.id)})
    assert usual.status_code == 201, usual.text
    assert usual.json()["number"].startswith("EXC-")
    body = payload(client, usual.json())
    assert any("ID card" in item for item in body["items"])
    assert body["last_working_date"] is None
    pdf(client.get(f"/letters/{usual.json()['id']}/pdf"))

    own = client.post(
        "/letters/exit-checklist",
        json={"user_id": str(staff.id), "items": [" Chisels ", "", "Shop key"]},
    )
    assert payload(client, own.json())["items"] == ["Chisels", "Shop key"]


# ------------------------------------------------------------------ settlement
def test_settlement_needs_the_person_to_have_left(client, db, owner):
    staff = ready_staff(db)
    resp = client.post("/letters/final-settlement", json={"user_id": str(staff.id)})
    assert resp.status_code == 409


def test_settlement_shows_the_same_figures_as_offboarding(client, db, owner):
    staff = ready_staff(db)
    worked(client, staff)
    figures = offboard(client, staff)
    resp = client.post("/letters/final-settlement", json={"user_id": str(staff.id)})
    assert resp.status_code == 201, resp.text
    letter = resp.json()
    assert letter["number"].startswith("FNF-")
    assert (
        Decimal(letter["amount"]) == Decimal(figures["net_to_pay"]) == Decimal("1300")
    )
    body = payload(client, letter)
    assert body["pending_daily"] == "1200.00"
    assert [(e["label"], e["amount"]) for e in body["extras"]] == [
        ("Leave encashment", "300.00")
    ]
    assert body["extras"][0]["detail"] == "bonus, 02 Mar 2026"
    assert body["gross"] == "1500.00"
    assert body["advance_taken_back"] == "200.00"
    assert body["advance_still_owed"] == "0.00"
    assert body["paid"] == []
    pdf(client.get(f"/letters/{letter['id']}/pdf"))


def test_settlement_after_the_final_pay_out_shows_it_as_paid(client, db, owner):
    staff = ready_staff(db)
    worked(client, staff)
    offboard(client, staff)
    paid = client.post(
        "/payroll/pay",
        json={
            "user_id": str(staff.id),
            "through": "2026-03-31",
            "deduction": "200",
            "method": "upi",
            "reference": "UTR9",
        },
    )
    assert paid.status_code == 201, paid.text
    resp = client.post("/letters/final-settlement", json={"user_id": str(staff.id)})
    assert Decimal(resp.json()["amount"]) == Decimal("0")
    body = payload(client, resp.json())
    assert [(p["amount"], p["reference"]) for p in body["paid"]] == [
        ("1300.00", "UTR9")
    ]
    assert body["advance_still_owed"] == "0.00"
    pdf(client.get(f"/letters/{resp.json()['id']}/pdf"))


def test_settlement_shows_an_advance_bigger_than_the_pay(client, db, owner):
    staff = ready_staff(db)
    worked(client, staff, advance="2000")
    offboard(client, staff)
    resp = client.post("/letters/final-settlement", json={"user_id": str(staff.id)})
    body = payload(client, resp.json())
    assert Decimal(resp.json()["amount"]) == Decimal("0")
    assert body["advance_taken_back"] == "1500.00"
    assert body["advance_still_owed"] == "500.00"


# ---------------------------------------------------------------- all three
def test_exit_papers_are_owner_only_and_can_be_edited(client, db, owner):
    staff = ready_staff(db)
    offboard(client, staff)
    ask = {"user_id": str(staff.id), "resigned_on": "2026-03-01"}
    paths = ["resignation-acceptance", "exit-checklist", "final-settlement"]
    act_as(make(db, "manager"))
    for path in paths:
        assert client.post(f"/letters/{path}", json=ask).status_code == 403, path
    act_as(owner)
    for path in paths:
        body = ask if path == "resignation-acceptance" else {"user_id": str(staff.id)}
        letter = client.post(f"/letters/{path}", json=body).json()
        again = client.put(f"/letters/{letter['id']}", json={**body, "notes": "x"})
        assert again.status_code == 200, again.text
        assert again.json()["number"] == letter["number"]
