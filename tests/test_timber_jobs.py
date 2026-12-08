"""Yard timber issued to a production job: the job shows the wood and what it cost."""

from decimal import Decimal
from uuid import UUID, uuid4

from app.models.timber import TimberLot, _today
from app.services import timber_jobs, timber_register
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401
from tests.test_timber_sale import make_lot


def D(v):
    return Decimal(str(v))


def make_job(c):
    r = c.post("/production/jobs", json={"custom_desc": "Pooja mandir"})
    assert r.status_code == 201, r.text
    return r.json()


def costed_lot(c, db):
    """30 pieces, 50 cft, bought for 100000: 2000 a cft."""
    yard, lot = make_lot(c, db)
    priced = c.post(
        "/timber/lots",
        json={
            "species_id": lot["species_id"],
            "form": "sawn",
            "pieces": 30,
            "length_ft": "10",
            "width_in": "12",
            "thickness_in": "2",
            "place_id": str(yard.id),
            "cost_total": "100000",
        },
    )
    assert priced.status_code == 201, priced.text
    return yard, priced.json()


def issue(c, lot, pieces, **body):
    return c.post(f"/timber/lots/{lot['id']}/issue", json={"pieces": pieces, **body})


def give_back(c, lot, job, pieces):
    return c.post(
        f"/timber/lots/{lot['id']}/return-from-job",
        json={"job_id": job["id"], "pieces": pieces},
    )


def wood(c, job):
    r = c.get(f"/production/jobs/{job['id']}/timber")
    assert r.status_code == 200, r.text
    return r.json()


def test_the_job_shows_its_wood_and_cost(client_as, db):
    c, _ = client_as("owner")
    yard, lot = costed_lot(c, db)
    job = make_job(c)
    r = issue(c, lot, 6, job_id=job["id"])  # 10 cft
    assert r.status_code == 200, r.text
    assert r.json()["pieces"] == 24
    assert r.json()["movements"][-1]["note"] == f"job {job['job_number']}"
    issue(c, lot, 3, job_id=job["id"], note="side panels")  # 5 cft

    got = wood(c, job)
    (row,) = got["lots"]
    assert (row["lot_code"], row["pieces"], D(row["cft"])) == (lot["lot_code"], 9, 15)
    assert D(row["cost"]) == 30000 and D(got["cost"]) == 30000
    assert D(got["cft"]) == 15 and got["without_cost"] == 0


def test_wood_given_back_leaves_the_job_and_returns_to_the_lot(client_as, db):
    c, _ = client_as("owner")
    yard, lot = costed_lot(c, db)
    job = make_job(c)
    issue(c, lot, 30, job_id=job["id"])  # the whole lot
    assert give_back(c, lot, job, 31).status_code == 422
    r = give_back(c, lot, job, 12)
    assert r.status_code == 200, r.text
    assert (r.json()["pieces"], r.json()["status"]) == (12, "in_stock")
    assert D(r.json()["cft"]) == 20
    assert D(wood(c, job)["cost"]) == 60000
    other = make_job(c)
    assert give_back(c, lot, other, 1).status_code == 422  # never had any
    give_back(c, lot, job, 18)
    assert wood(c, job)["lots"] == [] and D(wood(c, job)["cft"]) == 0
    today = _today()
    reg = timber_register.build(db, yard.id, today, today)
    assert [x["pieces"] for x in reg["other"]] == [12, 18]


def test_a_lot_with_no_cost_is_said_so(client_as, db):
    c, _ = client_as("owner")
    _yard, lot = make_lot(c, db)
    db.get(TimberLot, UUID(lot["id"])).cost_total = None
    db.commit()
    job = make_job(c)
    issue(c, lot, 6, job_id=job["id"])
    got = wood(c, job)
    assert got["lots"][0]["cost"] is None and got["without_cost"] == 1
    assert D(got["cost"]) == 0


def test_only_an_open_job_takes_wood(client_as, db):
    c, _ = client_as("owner")
    _yard, lot = make_lot(c, db)
    job = make_job(c)
    assert (
        c.post(
            f"/production/jobs/{job['id']}/cancel", json={"reason": "not needed"}
        ).status_code
        == 200
    )
    r = issue(c, lot, 1, job_id=job["id"])
    assert r.status_code == 400 and job["job_number"] in r.text
    assert job["id"] not in [j["id"] for j in c.get("/timber/open-jobs").json()]
    unknown = "00000000-0000-0000-0000-000000000000"
    assert issue(c, lot, 1, job_id=unknown).status_code == 404
    assert issue(c, lot, 1).status_code == 422  # neither a job nor a note
    assert issue(c, lot, 1, note="for the door").status_code == 200  # as before


def test_the_yard_can_choose_from_the_open_jobs(client_as, db):
    c, _ = client_as("owner")
    job = make_job(c)
    rows = c.get("/timber/open-jobs").json()
    row = next(j for j in rows if j["id"] == job["id"])
    assert row["job_number"] == job["job_number"] and row["what"] == "Pooja mandir"


def test_cost_is_left_out_for_those_who_may_not_see_the_yard(client_as, db):
    c, _ = client_as("owner")
    _yard, lot = costed_lot(c, db)
    job = make_job(c)
    issue(c, lot, 6, job_id=job["id"])
    got = timber_jobs.used(db, UUID(job["id"]), with_cost=False)
    assert got["cft"] == 10 and got["cost"] is None
    assert got["lots"][0]["cost"] is None
    c, _ = client_as("sales")  # no production jobs at all
    assert c.get(f"/production/jobs/{job['id']}/timber").status_code == 403


def test_a_job_for_a_product_says_which(client_as, db):
    c, _ = client_as("owner")
    sku = f"MANDIR-{uuid4().hex[:6]}"
    item = c.post(
        "/items/",
        json={"sku": sku, "name": sku, "selling_price": 5000, "current_stock": 0},
    ).json()
    job = c.post("/production/jobs", json={"item_id": item["id"]}).json()
    assert job["item_name"] == sku
    assert c.get(f"/production/jobs/{job['id']}").json()["item_name"] == sku


def test_a_product_with_no_bom_can_start(client_as, db):
    c, _ = client_as("owner")
    item = c.post(
        "/items",
        json={"name": f"Mandapam {uuid4().hex[:6]}", "selling_price": "1000"},
    )
    assert item.status_code in (200, 201), item.text
    r = c.post("/production/jobs", json={"item_id": item.json()["id"]})
    assert r.status_code == 201, r.text
    r = c.patch(f"/production/jobs/{r.json()['id']}/start")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "in_progress"


def test_a_lot_cost_entered_later_shows_on_the_job(client_as, db):
    c, _ = client_as("owner")
    yard, lot = make_lot(c, db)
    url = f"/timber/lots/{lot['id']}/cost"
    assert c.put(url, json={"cost_total": None}).status_code == 200
    job = make_job(c)
    issue(c, lot, lot["pieces"], job_id=job["id"])  # used up: still editable
    assert wood(c, job)["without_cost"] == 1

    r = c.put(url, json={"cost_total": "5000"})
    assert r.status_code == 200, r.text
    got = wood(c, job)
    assert D(got["cost"]) == D("5000") and got["without_cost"] == 0

    assert c.put(url, json={"cost_total": "-1"}).status_code == 422
    assert c.put(url, json={}).status_code == 422
    assert c.put(url, json={"cost_total": None}).status_code == 200  # taken off
    assert wood(c, job)["without_cost"] == 1

    worker, _ = client_as("worker")
    assert worker.put(url, json={"cost_total": "1"}).status_code == 403
