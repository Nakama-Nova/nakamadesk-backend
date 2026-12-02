"""Professional tax by state: Andhra Pradesh (monthly), Karnataka (monthly, February differs) and
Tamil Nadu (half-yearly, taken in March and September). The slab figures are the seeded ones.
"""

from datetime import date
from decimal import Decimal

import pytest

from app.models.plant_unit import PlantUnit
from app.models.statutory import PtSlab, StatutoryRate
from app.services import statutory_service as svc
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_statutory import KARNATAKA, LOW, RATES, body, run

D = Decimal
AP = [
    {"min_amount": 0, "max_amount": 15000, "amount": 0, "feb_amount": None},
    {
        "min_amount": D("15000.01"),
        "max_amount": 20000,
        "amount": 150,
        "feb_amount": None,
    },
    {
        "min_amount": D("20000.01"),
        "max_amount": None,
        "amount": 200,
        "feb_amount": None,
    },
]
TN = [
    {
        "min_amount": a,
        "max_amount": b,
        "amount": c,
        "feb_amount": None,
        "period_months": 6,
        "collect_months": "3,9",
    }
    for a, b, c in (
        (0, 21000, 0),
        (D("21000.01"), 30000, 135),
        (D("30000.01"), 45000, 315),
        (D("45000.01"), 60000, 690),
        (D("60000.01"), 75000, 1025),
        (D("75000.01"), None, 1250),
    )
]


@pytest.mark.parametrize(
    "gross,tax", [(15000, 0), (15001, 150), (20000, 150), (20001, 200), (90000, 200)]
)
def test_andhra_pradesh_slabs_every_month(gross, tax):
    for month in (1, 2, 7):
        assert svc.pt_for(AP, gross, month) == tax


def test_tamil_nadu_takes_the_half_years_tax_only_in_march_and_september():
    # 12,000 a month is 72,000 over the half year: the 60,001-75,000 slab, 1,025
    assert [svc.pt_for(TN, 12000, m) for m in range(1, 13)] == [
        0,
        0,
        1025,
        0,
        0,
        0,
        0,
        0,
        1025,
        0,
        0,
        0,
    ]
    assert svc.pt_detail(TN, 12000, 9) == (
        D(1025),
        True,
    )  # estimated from this month's pay
    assert svc.pt_detail(TN, 12000, 8) == (D(0), False)
    assert (
        svc.pt_for(TN, 3000, 3) == 0
    )  # 18,000 over the half year: under the 21,000 floor
    assert svc.pt_for(TN, 20000, 9) == 1250  # 120,000 over the half year: the top slab


def test_the_month_result_carries_the_state_and_the_estimate_flag():
    structure = {**LOW, "pt_state": "Tamil Nadu"}
    sept = svc.compute(structure, 30, 30, 9, RATES, TN)
    assert (
        sept["professional_tax"] == 1250 and sept["pt_estimated"] is True
    )  # 18,000 x 6 = 108,000
    assert (
        sept["net_pay"]
        == sept["gross"] - sept["pf"]["employee"] - sept["esi"]["employee"] - 1250
    )
    nov = svc.compute(structure, 30, 30, 11, RATES, TN)
    assert nov["professional_tax"] == 0 and nov["pt_estimated"] is False
    assert run(LOW, month=11)["pt_estimated"] is False  # monthly states are exact


def seed(db):
    db.query(StatutoryRate).delete()
    db.query(PtSlab).delete()
    for key, value in RATES.items():
        law, code = key.split(".")
        db.add(
            StatutoryRate(law=law, code=code, value=value, from_date=date(2000, 1, 1))
        )
    for state, slabs in (
        ("Karnataka", KARNATAKA),
        ("Andhra Pradesh", AP),
        ("Tamil Nadu", TN),
    ):
        for s in slabs:
            db.add(PtSlab(state=state, from_date=date(2000, 1, 1), **s))
    db.commit()


def test_the_states_with_slabs_are_listed_and_a_preview_uses_the_persons_state(
    client, db
):
    seed(db)
    act_as(make_user(db, "manager"))
    got = {
        s["state"]: s["half_yearly"] for s in client.get("/statutory/pt-states").json()
    }
    assert got == {"Andhra Pradesh": False, "Karnataka": False, "Tamil Nadu": True}
    ap = make_user(db, "worker")
    tn = make_user(db, "worker")
    wide = {
        "basic": "20000",
        "da": "0",
        "hra": "0",
        "other_allowance": "0",
        "effective_from": "2026-04-01",
    }
    client.put(
        f"/statutory/structure/{ap.id}", json=body(**wide, pt_state="Andhra Pradesh")
    )
    client.put(
        f"/statutory/structure/{tn.id}", json=body(**wide, pt_state="Tamil Nadu")
    )

    def month(who, m):
        r = client.get(
            "/statutory/preview",
            params={"user_id": str(who.id), "month": m, "paid_days": "30"},
        )
        return r.json()

    assert (
        D(month(ap, "2026-11")["professional_tax"]) == 150
    )  # 20,000 is in the 150 slab
    assert D(month(tn, "2026-11")["professional_tax"]) == 0
    sept = month(tn, "2026-09")
    assert (
        D(sept["professional_tax"]) == 1250 and sept["pt_estimated"] is True
    )  # 20,000 x 6 = 120,000


def test_a_place_carries_its_state_and_an_update_that_leaves_it_out_keeps_it(client_as):
    c, _ = client_as("owner")
    base = {
        "name": "Vizag shop",
        "code": "VZG",
        "latitude": 17.7,
        "longitude": 83.2,
        "radius_m": 30,
        "kind": "shop",
    }
    made = c.post("/plant-units/", json={**base, "state": "Andhra Pradesh"})
    assert (
        made.status_code == 201 and made.json()["state"] == "Andhra Pradesh"
    ), made.text
    uid = made.json()["id"]
    assert (
        c.put(f"/plant-units/{uid}", json=base).json()["state"] == "Andhra Pradesh"
    )  # an old client keeps it
    assert (
        c.put(f"/plant-units/{uid}", json={**base, "state": "Tamil Nadu"}).json()[
            "state"
        ]
        == "Tamil Nadu"
    )
    assert (
        c.put(f"/plant-units/{uid}", json={**base, "state": ""}).json()["state"] is None
    )  # blank clears it
    assert PlantUnit.__table__.c.state.nullable
