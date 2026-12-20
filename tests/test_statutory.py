"""Statutory pay: the PF / ESI / professional tax maths, dated rates, salary structures and the
preview route. Figures are worked by hand in the comments so a wrong rate shows as a wrong test.
"""

import calendar
from datetime import date
from decimal import Decimal

import pytest

from app.models.attendance import Attendance
from app.models.statutory import PtSlab, StatutoryRate
from app.services import statutory_service as svc
from tests.test_iam import act_as, make_user, seeded  # noqa: F401

D = Decimal
RATES = {
    "pf.employee_pct": D(12),
    "pf.employer_total_pct": D(12),
    "pf.eps_pct": D("8.33"),
    "pf.edli_pct": D("0.5"),
    "pf.admin_pct": D("0.5"),
    "pf.wage_ceiling": D(15000),
    "esi.employee_pct": D("0.75"),
    "esi.employer_pct": D("3.25"),
    "esi.wage_ceiling": D(21000),
}
KARNATAKA = [
    {"min_amount": 0, "max_amount": D("24999.99"), "amount": 0, "feb_amount": None},
    {"min_amount": 25000, "max_amount": None, "amount": 200, "feb_amount": 300},
]
LOW = {
    "basic": 10000,
    "da": 2000,
    "hra": 4000,
    "other_allowance": 2000,
    "pf_applicable": True,
    "esi_applicable": True,
    "pt_state": "Karnataka",
}
HIGH = {
    "basic": 20000,
    "da": 5000,
    "hra": 10000,
    "other_allowance": 5000,
    "pf_applicable": True,
    "esi_applicable": True,
    "pt_state": "Karnataka",
}


def run(structure, paid=30, basis=30, month=11):
    return svc.compute(structure, paid, basis, month, RATES, KARNATAKA)


def test_a_full_month_on_a_modest_salary():
    r = run(LOW)
    assert r["gross"] == 18000
    # PF wage = basic + DA = 12,000 (under the 15,000 ceiling)
    assert r["pf"]["wage"] == 12000 and r["pf"]["employee"] == 1440
    # pension share 8.33% of 12,000 = 999.6 -> 1,000; the rest of the employer's 12% (1,440) is PF
    assert r["pf"]["employer_eps"] == 1000 and r["pf"]["employer_epf"] == 440
    assert r["pf"]["edli"] == 60 and r["pf"]["admin"] == 60
    # ESI: gross 18,000 is under 21,000: 0.75% = 135, employer 3.25% = 585
    assert (
        r["esi"]["applies"]
        and r["esi"]["employee"] == 135
        and r["esi"]["employer"] == 585
    )
    assert r["professional_tax"] == 0 and r["tds"] is None
    assert r["total_deductions"] == 1575 and r["net_pay"] == 16425
    assert r["employer_cost"] == 18000 + 1000 + 440 + 60 + 60 + 585


def test_a_part_month_prorates_every_component_and_esi_rounds_up():
    r = run(LOW, paid=15)  # half the month
    assert (
        r["earned"] == {"basic": 5000, "da": 1000, "hra": 2000, "other_allowance": 1000}
        and r["gross"] == 9000
    )
    assert r["pf"]["wage"] == 6000 and r["pf"]["employee"] == 720
    assert (
        r["esi"]["employee"] == 68
    )  # 0.75% of 9,000 = 67.5, always up to the next rupee
    assert r["net_pay"] == 9000 - 720 - 68


def test_above_the_esi_limit_esi_does_not_apply_and_pf_is_capped():
    r = run(HIGH)
    assert r["gross"] == 40000 and not r["esi"]["applies"] and r["esi"]["employee"] == 0
    # PF wage 25,000 capped at 15,000: employee 1,800; pension 8.33% of 15,000 = 1,249.5 -> 1,250
    assert r["pf"]["wage"] == 15000 and r["pf"]["employee"] == 1800
    assert r["pf"]["employer_eps"] == 1250 and r["pf"]["employer_epf"] == 550
    assert r["pf"]["edli"] == 75 and r["pf"]["admin"] == 75
    assert (
        r["professional_tax"] == 200 and run(HIGH, month=2)["professional_tax"] == 300
    )  # February differs


def test_pf_on_the_full_wage_when_chosen():
    r = run({**HIGH, "pf_on_full_wage": True})
    assert r["pf"]["wage"] == 25000 and r["pf"]["employee"] == 3000
    assert (
        r["pf"]["employer_eps"] == 1250 and r["pf"]["employer_epf"] == 1750
    )  # the pension share stays capped
    assert r["pf"]["edli"] == 75 and r["pf"]["admin"] == 125


def test_switches_turn_things_off():
    r = run({**LOW, "pf_applicable": False, "esi_applicable": False, "pt_state": None})
    assert (
        r["pf"]["employee"] == 0 and not r["esi"]["applies"] and r["net_pay"] == 18000
    )


def test_the_professional_tax_slab_edges():
    assert svc.pt_for(KARNATAKA, 24999, 6) == 0
    assert (
        svc.pt_for(KARNATAKA, 25000, 6) == 200
        and svc.pt_for(KARNATAKA, 25000, 2) == 300
    )
    assert svc.pt_for([], 50000, 6) == 0


def test_rounding_helpers():
    assert svc.rupee("999.5") == 1000 and svc.rupee("999.49") == 999
    assert svc.rupee_up("0.75") == 1 and svc.rupee_up("135") == 135


@pytest.mark.parametrize("paid", [-1, 31])
def test_days_outside_the_month_are_refused(paid):
    with pytest.raises(ValueError, match="paid days"):
        run(LOW, paid=paid)


# ---- the database side and the routes ----


@pytest.fixture
def rates_seeded(db):
    db.query(StatutoryRate).delete()
    db.query(PtSlab).delete()
    for key, value in RATES.items():
        law, code = key.split(".")
        db.add(
            StatutoryRate(law=law, code=code, value=value, from_date=date(2000, 1, 1))
        )
    for s in KARNATAKA:
        db.add(PtSlab(state="Karnataka", from_date=date(2000, 1, 1), **s))
    db.commit()


def body(**over):
    return {
        "basic": "10000",
        "da": "2000",
        "hra": "4000",
        "other_allowance": "2000",
        "pt_state": "Karnataka",
        **over,
    }


def test_rates_are_dated_so_an_old_month_keeps_its_rate(db, rates_seeded):
    db.add(
        StatutoryRate(
            law="pf", code="wage_ceiling", value=D(25000), from_date=date(2027, 4, 1)
        )
    )
    db.commit()
    assert svc.rates_on(db, date(2026, 11, 1))["pf.wage_ceiling"] == 15000
    assert svc.rates_on(db, date(2027, 5, 1))["pf.wage_ceiling"] == 25000


def test_set_a_structure_then_preview_a_month(client, db, rates_seeded):
    act_as(make_user(db, "manager"))
    person = make_user(db, "worker")
    assert (
        client.get(
            "/statutory/preview", params={"user_id": str(person.id), "month": "2026-11"}
        ).status_code
        == 404
    )
    put = client.put(
        f"/statutory/structure/{person.id}", json=body(effective_from="2026-04-01")
    )
    assert put.status_code == 200, put.text
    r = client.get(
        "/statutory/preview",
        params={"user_id": str(person.id), "month": "2026-11", "paid_days": "30"},
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert (
        D(out["gross"]) == 18000
        and D(out["pf"]["employee"]) == 1440
        and D(out["net_pay"]) == 16425
    )
    assert out["basis_days"] == 30 and out["tds"] is None
    assert (
        client.get(
            "/statutory/preview",
            params={"user_id": str(person.id), "month": "2026-11", "paid_days": "31"},
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/statutory/preview", params={"user_id": str(person.id), "month": "2026-13"}
        ).status_code
        == 422
    )


def test_a_new_structure_applies_from_its_date_and_old_months_keep_theirs(
    client, db, rates_seeded
):
    act_as(make_user(db, "manager"))
    person = make_user(db, "worker")
    client.put(
        f"/statutory/structure/{person.id}", json=body(effective_from="2026-04-01")
    )
    client.put(
        f"/statutory/structure/{person.id}",
        json=body(
            basic="20000",
            da="5000",
            hra="10000",
            other_allowance="5000",
            effective_from="2026-10-01",
        ),
    )

    def gross(m):
        whole = calendar.monthrange(int(m[:4]), int(m[5:]))[
            1
        ]  # a full month: every day paid
        r = client.get(
            "/statutory/preview",
            params={"user_id": str(person.id), "month": m, "paid_days": str(whole)},
        )
        return D(r.json()["gross"])

    assert gross("2026-09") == 18000 and gross("2026-10") == 40000
    history = client.get(f"/statutory/structure/{person.id}").json()
    assert [h["effective_from"] for h in history] == ["2026-10-01", "2026-04-01"]


def test_days_come_from_the_attendance_book_unless_given(client, db, rates_seeded):
    act_as(make_user(db, "manager"))
    person = make_user(db, "worker")
    for day, status in (
        (2, "present"),
        (3, "present"),
        (4, "half-day"),
        (5, "leave"),
        (6, "absent"),
    ):
        db.add(
            Attendance(
                user_id=person.id,
                date=date(2026, 11, day),
                status=status,
                daily_wage=0,
                recorded_by=person.id,
            )
        )
    db.commit()
    client.put(
        f"/statutory/structure/{person.id}", json=body(effective_from="2026-04-01")
    )
    out = client.get(
        "/statutory/preview", params={"user_id": str(person.id), "month": "2026-11"}
    ).json()
    assert D(out["paid_days"]) == D("3.5")  # 2 present + half + paid leave
    assert D(out["gross"]) == 2100  # 3.5 / 30 of 18,000


def test_the_rates_in_force_are_listed(client, db, rates_seeded):
    act_as(make_user(db, "manager"))
    got = {r["key"]: D(r["value"]) for r in client.get("/statutory/rates").json()}
    assert got["pf.employee_pct"] == 12 and got["esi.wage_ceiling"] == 21000


def test_only_the_paymasters_see_salary_figures(client, db, rates_seeded):
    person = make_user(db, "worker")
    act_as(make_user(db, "accountant"))  # looks at the rates, sets nobody's salary
    assert client.get("/statutory/rates").status_code == 200
    assert (
        client.put(f"/statutory/structure/{person.id}", json=body()).status_code == 403
    )
    for role in ("sales", "worker", "achari"):
        act_as(make_user(db, role))
        assert (
            client.put(f"/statutory/structure/{person.id}", json=body()).status_code
            == 403
        )
        assert (
            client.get(
                "/statutory/preview",
                params={"user_id": str(person.id), "month": "2026-11"},
            ).status_code
            == 403
        )
        assert client.get("/statutory/rates").status_code == 403
    act_as(make_user(db, "owner"))
    assert (
        client.put(f"/statutory/structure/{person.id}", json=body()).status_code == 200
    )


def test_esi_carry_keeps_a_person_covered_when_the_limit_is_passed_mid_period():
    r = svc.compute(HIGH, 30, 30, 11, RATES, KARNATAKA, esi_carry=True)
    assert r["esi"]["applies"] and r["esi"]["employee"] == 300  # 0.75% of 40,000
    assert svc.compute(HIGH, 30, 30, 11, RATES, KARNATAKA)["esi"]["applies"] is False
    off = {**HIGH, "esi_applicable": False}  # the switch still wins
    assert not svc.compute(off, 30, 30, 11, RATES, KARNATAKA, esi_carry=True)["esi"][
        "applies"
    ]


def test_esi_carry_follows_the_contribution_period(client, db, rates_seeded):
    act_as(make_user(db, "manager"))
    person = make_user(db, "worker")
    low = body(effective_from="2026-10-01")
    assert client.put(f"/statutory/structure/{person.id}", json=low).status_code == 200
    raised = {**low, "effective_from": "2026-12-01", "basic": 30000}
    assert (
        client.put(f"/statutory/structure/{person.id}", json=raised).status_code == 200
    )
    # December is in the Oct-Mar period that began inside the limit: still covered
    assert svc.esi_carried(db, person.id, 2026, 12) is True
    assert svc.esi_carried(db, person.id, 2027, 2) is True
    # October is the first month of its period, April starts a new one judged on its own pay
    assert svc.esi_carried(db, person.id, 2026, 10) is False
    assert svc.esi_carried(db, person.id, 2027, 4) is False
    out = client.get(
        "/statutory/preview",
        params={"user_id": str(person.id), "month": "2026-12", "paid_days": "31"},
    ).json()
    assert out["esi"]["applies"] is True
    # Someone already over the limit when the period began is not carried
    rich = make_user(db, "worker")
    assert (
        client.put(
            f"/statutory/structure/{rich.id}",
            json={**raised, "effective_from": "2026-10-01"},
        ).status_code
        == 200
    )
    assert svc.esi_carried(db, rich.id, 2026, 12) is False
