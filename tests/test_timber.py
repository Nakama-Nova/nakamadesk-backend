"""Timber depot: the volume rules, receiving and moving lots, the ledger, and place scope."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.services import timber_service as svc
from app.services.profit_service import india_today
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_iam_place_scope import place_manager
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401


def D(v):
    return Decimal(str(v))


# ---- the volume rules, no database ----


def test_sawn_volume_is_length_width_thickness_over_144():
    assert (
        svc.piece_cft("sawn", 10, width_in=12, thickness_in=2) == D(10 * 12 * 2) / 144
    )
    assert svc.lot_cft(30, form="sawn", length_ft=10, width_in=12, thickness_in=2) == D(
        "50.000"
    )


def test_log_volume_uses_the_quarter_girth_rule():
    # girth 48 in -> quarter girth 12 in; 12 x 12 x 10 ft / 144 = 10 cft
    assert svc.piece_cft("log", 10, girth_in=48) == D(10)
    assert svc.lot_cft(3, form="log", length_ft=10, girth_in=48) == D("30.000")


def test_cubic_metres():
    assert svc.to_m3("35.3147") == D("1.000")


@pytest.mark.parametrize(
    "kw,words",
    [
        ({"form": "sawn", "length_ft": 10, "width_in": 12}, "width and thickness"),
        ({"form": "log", "length_ft": 10}, "girth"),
        ({"form": "sawn", "length_ft": 0, "width_in": 1, "thickness_in": 1}, "length"),
        ({"form": "plank", "length_ft": 1}, "log or sawn"),
    ],
)
def test_bad_measures_say_what_is_missing(kw, words):
    with pytest.raises(ValueError, match=words):
        svc.piece_cft(**kw)


# ---- the routes ----


def setup_masters(c):
    sp = c.post(
        "/timber/species",
        json={"name": f"Teak {uuid.uuid4().hex[:6]}", "local_name": "Saguvani"},
    )
    gr = c.post(
        "/timber/grades", json={"name": f"A {uuid.uuid4().hex[:6]}", "sort_order": 1}
    )
    assert sp.status_code == 201 and gr.status_code == 201, (sp.text, gr.text)
    return sp.json(), gr.json()


def receive(c, species, grade, place, **over):
    body = {
        "species_id": species["id"],
        "grade_id": grade["id"],
        "form": "sawn",
        "length_ft": 10,
        "width_in": 12,
        "thickness_in": 2,
        "pieces": 30,
        "place_id": str(place.id),
        "bay": "Stack 3",
        "cost_total": "60000",
        **over,
    }
    return c.post("/timber/lots", json=body)


def test_a_lot_is_received_issued_counted_and_used_up(client_as, db):
    c, _ = client_as("manager")
    yard = make_location(db, "Yard")
    sp, gr = setup_masters(c)
    r = receive(c, sp, gr, yard, permit_no="TP-118")
    assert r.status_code == 201, r.text
    lot = r.json()
    assert (
        lot["lot_code"].startswith("TL-")
        and D(lot["cft"]) == 50
        and lot["pieces"] == 30
    )
    assert D(lot["m3"]) == svc.to_m3(50) and [m["kind"] for m in lot["movements"]] == [
        "receive"
    ]

    issued = c.post(
        f"/timber/lots/{lot['id']}/issue",
        json={"pieces": 10, "note": "Order 118 doors"},
    ).json()
    assert issued["pieces"] == 20 and D(issued["cft"]) == D("33.333")
    assert (
        c.post(
            f"/timber/lots/{lot['id']}/issue", json={"pieces": 99, "note": "too many"}
        ).status_code
        == 422
    )

    counted = c.post(
        f"/timber/lots/{lot['id']}/adjust",
        json={"counted_pieces": 18, "note": "count found 2 short"},
    ).json()
    assert counted["pieces"] == 18 and D(counted["cft"]) == D("30.000")

    rest = c.post(
        f"/timber/lots/{lot['id']}/issue", json={"pieces": 18, "note": "the rest"}
    ).json()
    assert (
        rest["status"] == "used_up" and D(rest["cft"]) == 0 and rest["pieces"] == 0
    )  # no sliver left
    ledger = [(m["kind"], m["pieces_delta"]) for m in rest["movements"]]
    assert ledger == [("receive", 30), ("issue", -10), ("adjust", -2), ("issue", -18)]
    assert sum(m[1] for m in ledger) == 0  # the ledger rebuilds the lot
    assert (
        c.post(
            f"/timber/lots/{lot['id']}/move", json={"place_id": str(yard.id)}
        ).status_code
        == 409
    )


def test_write_off_move_and_seasoning(client_as, db):
    c, _ = client_as("manager")
    a, b = make_location(db, "Yard A"), make_location(db, "Yard B")
    sp, gr = setup_masters(c)
    lot = receive(
        c,
        sp,
        gr,
        a,
        form="log",
        width_in=None,
        thickness_in=None,
        girth_in=48,
        length_ft=10,
        pieces=4,
    ).json()
    assert D(lot["cft"]) == 40
    moved = c.post(
        f"/timber/lots/{lot['id']}/move", json={"place_id": str(b.id), "bay": "Shed 1"}
    ).json()
    assert moved["place_id"] == str(b.id) and moved["bay"] == "Shed 1"
    dried = c.post(
        f"/timber/lots/{lot['id']}/seasoning", json={"state": "air_dried"}
    ).json()
    assert (
        dried["seasoning"] == "air_dried"
        and dried["seasoning_changed_on"] == india_today().isoformat()
    )
    gone = c.post(
        f"/timber/lots/{lot['id']}/write-off",
        json={"pieces": 1, "note": "termite damage"},
    ).json()
    assert gone["pieces"] == 3 and D(gone["cft"]) == 30


def test_bad_entries_are_refused(client_as, db):
    c, _ = client_as("manager")
    yard = make_location(db, "Yard")
    sp, gr = setup_masters(c)
    assert (
        receive(c, sp, gr, yard, width_in=None).status_code == 422
    )  # sawn without a width
    assert receive(c, sp, gr, yard, pieces=0).status_code == 422
    dup = c.post("/timber/species", json={"name": sp["name"]})
    assert dup.status_code == 409


def test_measure_previews_the_volume(client_as):
    c, _ = client_as("manager")
    r = c.get(
        "/timber/measure",
        params={
            "form": "sawn",
            "length_ft": 10,
            "width_in": 12,
            "thickness_in": 2,
            "pieces": 30,
        },
    )
    assert r.status_code == 200 and D(r.json()["lot_cft"]) == 50
    assert (
        c.get("/timber/measure", params={"form": "log", "length_ft": 10}).status_code
        == 422
    )


def test_listing_filters_summary_and_the_permit_flag(client_as, db):
    c, _ = client_as("manager")
    yard = make_location(db, "Yard")
    sp, gr = setup_masters(c)
    fresh = receive(c, sp, gr, yard).json()
    old = receive(
        c,
        sp,
        gr,
        yard,
        permit_no="TP-1",
        permit_expiry=str(date.today() - timedelta(days=3)),
        received_on=str(date.today() - timedelta(days=40)),
    ).json()
    rows = c.get("/timber/lots", params={"place_id": str(yard.id)}).json()
    assert [r["id"] for r in rows] == [old["id"], fresh["id"]]  # oldest first
    assert rows[0]["permit_expired"] is True and rows[1]["permit_expired"] is False
    assert [
        r["id"] for r in c.get("/timber/lots", params={"q": fresh["lot_code"]}).json()
    ] == [fresh["id"]]
    assert c.get(
        "/timber/lots", params={"seasoning": "kiln_dried"}
    ).json() == [] or all(
        r["seasoning"] == "kiln_dried"
        for r in c.get("/timber/lots", params={"seasoning": "kiln_dried"}).json()
    )
    s = [
        x
        for x in c.get("/timber/summary").json()
        if x["species_id"] == sp["id"] and x["place_id"] == str(yard.id)
    ]
    assert len(s) == 1 and s[0]["lots"] == 2 and D(s[0]["cft"]) == 100


def test_a_depot_manager_works_only_in_their_own_yard(client, db):
    mine, theirs = make_location(db, "Yard"), make_location(db, "Yard")
    act_as(make_user(db, "manager"))
    sp, gr = setup_masters(client)
    other = receive(client, sp, gr, theirs).json()
    pm = place_manager(db, client, mine)
    act_as(pm)
    assert receive(client, sp, gr, theirs).status_code == 403
    own = receive(client, sp, gr, mine)
    assert own.status_code == 201
    ids = {r["id"] for r in client.get("/timber/lots").json()}
    assert own.json()["id"] in ids and other["id"] not in ids
    assert client.get(f"/timber/lots/{other['id']}").status_code == 403
    assert (
        client.post(
            f"/timber/lots/{other['id']}/issue", json={"pieces": 1, "note": "steal"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/timber/lots/{own.json()['id']}/move", json={"place_id": str(theirs.id)}
        ).status_code
        == 403
    )
    assert (
        client.post("/timber/species", json={"name": "Sal"}).status_code == 403
    )  # masters are for everywhere-managers
    assert {x["place_id"] for x in client.get("/timber/summary").json()} <= {
        str(mine.id)
    }


def test_who_may_see_the_yard(client_as, db):
    yard = make_location(db, "Yard")
    boss, _ = client_as("manager")
    sp, gr = setup_masters(boss)
    lot = receive(boss, sp, gr, yard).json()
    achari, _ = client_as("achari")
    assert achari.get("/timber/lots").status_code == 200  # can look
    assert achari.get(f"/timber/lots/{lot['id']}").status_code == 200
    assert receive(achari, sp, gr, yard).status_code == 403
    assert (
        achari.post(
            f"/timber/lots/{lot['id']}/issue", json={"pieces": 1, "note": "no right"}
        ).status_code
        == 403
    )
    for role in ("worker", "sales"):
        other, _ = client_as(role)
        assert other.get("/timber/lots").status_code == 403


# ---- sawing logs into sawn lots ----


def logs(c, species, grade, place, **over):
    """4 logs of 10 cft each, 40,000 the lot."""
    return receive(
        c,
        species,
        grade,
        place,
        **{
            "form": "log",
            "width_in": None,
            "thickness_in": None,
            "girth_in": 48,
            "pieces": 4,
            "cost_total": "40000",
            "permit_no": "TP-7",
            **over,
        },
    ).json()


def plank(pieces, **over):
    # 10 ft x 12 in x 2 in = 1.667 cft a piece
    return {
        "pieces": pieces,
        "length_ft": 10,
        "width_in": 12,
        "thickness_in": 2,
        **over,
    }


def saw(c, lot, outputs, pieces=2):
    return c.post(
        f"/timber/lots/{lot['id']}/convert",
        json={"pieces": pieces, "outputs": outputs, "note": "band saw"},
    )


def test_logs_become_sawn_lots_with_waste_and_the_cost_follows_the_wood(client_as, db):
    c, _ = client_as("manager")
    yard = make_location(db, "Yard")
    sp, gr = setup_masters(c)
    lot = logs(c, sp, gr, yard)
    other = c.post("/timber/grades", json={"name": f"B {uuid.uuid4().hex[:6]}"}).json()

    r = saw(c, lot, [plank(6), plank(3, grade_id=other["id"], bay="Shed 2")])
    assert r.status_code == 201, r.text
    out = r.json()
    assert D(out["taken_cft"]) == 20 and D(out["sawn_cft"]) == 15
    assert D(out["waste_cft"]) == 5 and D(out["yield_percent"]) == 75
    src = out["source"]
    assert src["pieces"] == 2 and D(src["cft"]) == 20
    first, second = out["lots"]
    assert (first["form"], first["pieces"], D(first["cft"])) == ("sawn", 6, 10)
    assert first["source_lot_id"] == lot["id"] and first["girth_in"] is None
    assert (first["species_id"], first["grade_id"]) == (sp["id"], gr["id"])
    assert (second["grade_id"], second["bay"]) == (other["id"], "Shed 2")
    assert first["permit_no"] == "TP-7" and first["place_id"] == str(yard.id)
    # half the logs cost 20,000; the waste is paid for by the planks, split by volume
    assert D(first["cost_total"]) == D("13333.33")
    assert D(second["cost_total"]) == D("6666.67")
    last = src["movements"][-1]
    assert (last["kind"], last["pieces_delta"]) == ("issue", -2)
    assert first["lot_code"] in last["note"] and "waste 5.000 cft" in last["note"]
    assert lot["lot_code"] in first["movements"][0]["note"]


def test_sawing_the_last_log_uses_the_lot_up(client_as, db):
    c, _ = client_as("manager")
    yard = make_location(db, "Yard")
    sp, gr = setup_masters(c)
    lot = logs(c, sp, gr, yard, cost_total=None)
    r = saw(c, lot, [plank(6)], pieces=4)
    assert r.status_code == 201, r.text
    assert r.json()["source"]["status"] == "used_up"
    assert r.json()["lots"][0]["cost_total"] is None


@pytest.mark.parametrize(
    "outputs,pieces,words",
    [
        ([plank(13)], 2, "more than"),  # 21.667 cft out of 20
        ([plank(1)], 5, "4 piece"),
        ([{"pieces": 1, "length_ft": 10, "width_in": 12}], 1, "thickness_in"),
        ([], 1, "outputs"),
        ([plank(1, grade_id=str(uuid.uuid4()))], 1, "grade"),
    ],
)
def test_a_conversion_that_cannot_be_changes_nothing(
    client_as, db, outputs, pieces, words
):
    c, _ = client_as("manager")
    yard = make_location(db, "Yard")
    sp, gr = setup_masters(c)
    lot = logs(c, sp, gr, yard)
    r = saw(c, lot, outputs, pieces)
    assert r.status_code == 422 and words in r.text, r.text
    now = c.get(f"/timber/lots/{lot['id']}").json()
    assert now["pieces"] == 4 and len(now["movements"]) == 1
    assert len(c.get("/timber/lots", params={"place_id": str(yard.id)}).json()) == 1


def test_only_logs_are_sawn_and_only_in_my_own_yard(client_as, client, db):
    c, _ = client_as("manager")
    yard, far = make_location(db, "Yard"), make_location(db, "Far")
    sp, gr = setup_masters(c)
    sawn = receive(c, sp, gr, yard).json()
    r = saw(c, sawn, [plank(1)])
    assert r.status_code == 422 and "not a log" in r.text
    lot = logs(c, sp, gr, far)
    act_as(place_manager(db, client, yard))
    assert saw(client, lot, [plank(1)]).status_code == 403
