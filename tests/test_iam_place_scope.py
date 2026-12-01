"""Place-limited roles: one global Manager plus managers who only cover one place."""

from datetime import date

import pytest

from app.main import app  # noqa: F401  (client fixture wires overrides)
from app.models.attendance import Attendance
from app.models.stock_level import StockLevel
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import (  # noqa: F401
    make_item,
    make_location,
    move,
    only_my_locations,
    sell,
)


def place_manager(db, client, *places, role="manager"):
    """A worker who also holds `role`, but only at `places`."""
    person = make_user(db, "worker")
    act_as(make_user(db, "owner"))
    r = client.put(
        f"/iam/users/{person.id}/roles",
        json=[{"role_key": role, "plant_unit_id": str(p.id)} for p in places],
    )
    assert r.status_code == 200, r.text
    db.refresh(person)
    return person


def put_stock(db, item, place, qty):
    db.add(StockLevel(location_id=place.id, item_id=item.id, quantity=qty))
    db.commit()


def test_transfer_needs_the_right_at_both_ends(client, db):
    a, a2, b = (make_location(db, n) for n in ("Alpha", "Alpha2", "Beta"))
    item = make_item(db, stock=10)
    put_stock(db, item, a, 10)
    act_as(place_manager(db, client, a, a2))
    assert move(client, a, a2, 1, item_id=str(item.id)).status_code == 201
    assert move(client, a, b, 1, item_id=str(item.id)).status_code == 403
    assert move(client, b, a, 1, item_id=str(item.id)).status_code == 403
    # "not placed" is no place: global only
    assert move(client, None, a, 1, item_id=str(item.id)).status_code == 403


def test_stock_lists_show_only_my_places(client, db):
    a, b = make_location(db, "Alpha"), make_location(db, "Beta")
    item = make_item(db, stock=10)
    put_stock(db, item, a, 4)
    put_stock(db, item, b, 6)
    pm = place_manager(db, client, a)
    act_as(pm)
    rows = client.get("/stock/levels", params={"item_id": str(item.id)}).json()
    assert [r["location_id"] for r in rows] == [str(a.id)]
    assert client.get("/stock/unassigned").json() == []
    # a global manager sees both
    act_as(make_user(db, "manager"))
    rows = client.get("/stock/levels", params={"item_id": str(item.id)}).json()
    assert {r["location_id"] for r in rows} == {str(a.id), str(b.id)}


def test_transfer_history_shows_only_transfers_touching_my_places(client, db):
    a, b, c = (make_location(db, n) for n in ("Alpha", "Beta", "Gamma"))
    item = make_item(db, stock=10)
    put_stock(db, item, b, 5)
    act_as(make_user(db, "manager"))
    assert move(client, b, a, 1, item_id=str(item.id)).status_code == 201
    assert move(client, b, c, 1, item_id=str(item.id)).status_code == 201
    act_as(place_manager(db, client, a))
    mine = client.get("/stock/transfers").json()
    assert [t["to_location_id"] for t in mine] == [str(a.id)]
    act_as(make_user(db, "manager"))
    assert len(client.get("/stock/transfers").json()) >= 2


def test_place_manager_sells_and_reads_only_at_their_place(client, db):
    a, b = make_location(db, "Alpha"), make_location(db, "Beta")
    item = make_item(db, stock=20)
    act_as(make_user(db, "manager"))
    sale_b = sell(client, item, location_id=str(b.id)).json()["id"]
    sale_a0 = sell(client, item, location_id=str(a.id)).json()["id"]
    pm = place_manager(db, client, a)
    act_as(pm)
    assert sell(client, item, location_id=str(b.id)).status_code == 403
    ok = sell(client, item, location_id=str(a.id))
    assert ok.status_code == 200, ok.text
    ids = {s["id"] for s in client.get("/sales/").json()}
    assert ok.json()["id"] in ids and sale_a0 in ids and sale_b not in ids
    assert client.get(f"/sales/{sale_b}").status_code == 403
    assert client.get(f"/sales/{sale_b}/items").status_code == 403
    assert client.get(f"/sales/{sale_a0}").status_code == 200
    assert client.patch(f"/sales/{sale_b}", json={}).status_code == 403
    assert (
        client.post(f"/sales/{sale_b}/payments", json={"amount": 1}).status_code == 403
    )
    # a global manager still sees both
    act_as(make_user(db, "manager"))
    ids = {s["id"] for s in client.get("/sales/").json()}
    assert {sale_a0, sale_b} <= ids


def test_attendance_list_and_edit_follow_the_place(client, db):
    a, b = make_location(db, "Alpha"), make_location(db, "Beta")
    who = make_user(db, "worker")
    rows = []
    for place, day in ((a, 1), (b, 2)):
        r = Attendance(
            user_id=who.id,
            date=date(2030, 1, day),
            status="present",
            daily_wage=0,
            recorded_by=who.id,
            plant_unit_id=place.id,
        )
        db.add(r)
        rows.append(r)
    db.commit()
    mine = {str(r.id) for r in rows}
    ra, rb = str(rows[0].id), str(rows[1].id)
    act_as(place_manager(db, client, a))
    got = {
        r["id"]
        for r in client.get("/attendance/all", params={"user_id": str(who.id)}).json()
    } & mine
    assert got == {ra}
    assert (
        client.patch(f"/attendance/{rb}", json={"status": "absent"}).status_code == 403
    )
    assert (
        client.patch(f"/attendance/{ra}", json={"status": "absent"}).status_code == 200
    )
    act_as(make_user(db, "manager"))
    got = {
        r["id"]
        for r in client.get("/attendance/all", params={"user_id": str(who.id)}).json()
    } & mine
    assert got == mine


def test_routes_not_converted_stay_closed_to_a_place_manager(client, db):
    a = make_location(db, "Alpha")
    act_as(place_manager(db, client, a))
    assert client.get("/finance/accounts").status_code == 403  # plain require()
    assert client.get("/iam/me").json()["by_plant_unit"][str(a.id)]


@pytest.mark.parametrize("role,status", [("sales", 200), ("worker", 403)])
def test_built_in_roles_unchanged(client, db, role, status):
    act_as(make_user(db, role))
    assert client.get("/sales/").status_code == status


def test_machines_follow_the_place(client, db):
    from tests.test_machines_tools import machine_body

    a, b = make_location(db, "Alpha"), make_location(db, "Beta")
    act_as(make_user(db, "manager"))
    ma = client.post("/machines/", json=machine_body(location_id=str(a.id))).json()
    mb = client.post("/machines/", json=machine_body(location_id=str(b.id))).json()
    act_as(place_manager(db, client, a))
    ids = {m["id"] for m in client.get("/machines/").json()}
    assert ma["id"] in ids and mb["id"] not in ids
    assert mb["id"] not in {m["id"] for m in client.get("/machines/due").json()}
    assert client.get(f"/machines/{ma['id']}").status_code == 200
    assert client.get(f"/machines/{mb['id']}").status_code == 403
    assert (
        client.post(f"/machines/{mb['id']}/downtime", json={"reason": "x"}).status_code
        == 403
    )
    assert client.get(f"/machines/{mb['id']}/maintenance").status_code == 403
    assert (
        client.post("/machines/", json=machine_body(location_id=str(b.id))).status_code
        == 403
    )
    assert (
        client.post("/machines/", json=machine_body(location_id=str(a.id))).status_code
        == 201
    )
    # cannot move one of mine to another place
    body = machine_body(location_id=str(b.id))
    assert client.put(f"/machines/{ma['id']}", json=body).status_code == 403
    act_as(make_user(db, "manager"))
    ids = {m["id"] for m in client.get("/machines/").json()}
    assert {ma["id"], mb["id"]} <= ids


def test_tools_follow_the_place(client, db):
    from tests.test_machines_tools import tool_body

    a, b = make_location(db, "Alpha"), make_location(db, "Beta")
    act_as(make_user(db, "manager"))
    ta = client.post("/tools/", json=tool_body(location_id=str(a.id))).json()
    tb = client.post("/tools/", json=tool_body(location_id=str(b.id))).json()
    pm = place_manager(db, client, a)
    act_as(pm)
    ids = {t["id"] for t in client.get("/tools/").json()}
    assert ta["id"] in ids and tb["id"] not in ids
    assert client.get(f"/tools/{tb['id']}").status_code == 403
    assert client.get(f"/tools/{tb['id']}/history").status_code == 403
    assert (
        client.post(
            f"/tools/{tb['id']}/issue", json={"user_id": str(pm.id)}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/tools/{ta['id']}/issue", json={"user_id": str(pm.id)}
        ).status_code
        == 201
    )
    assert client.get("/tools/mine").status_code == 200
    act_as(make_user(db, "manager"))
    ids = {t["id"] for t in client.get("/tools/").json()}
    assert {ta["id"], tb["id"]} <= ids


# ---- staff home place and the ID card QR ----


def put_at(db, place, lat, lon):
    place.latitude, place.longitude = lat, lon
    db.commit()


def scan(client, card, lat, lon, **extra):
    return client.post(
        "/attendance/scan",
        json={
            "card": card,
            "latitude": lat,
            "longitude": lon,
            "accuracy_m": 5,
            **extra,
        },
    )


def test_staff_list_shows_people_who_work_at_my_places(client, db):
    a, b = make_location(db, "Alpha"), make_location(db, "Beta")
    wa, wb, wn = (make_user(db, "worker") for _ in range(3))
    wa.plant_unit_id, wb.plant_unit_id = a.id, b.id
    db.commit()
    act_as(place_manager(db, client, a))
    ids = {u["id"] for u in client.get("/auth/").json()}
    assert str(wa.id) in ids and str(wb.id) not in ids and str(wn.id) not in ids
    act_as(make_user(db, "manager"))
    ids = {u["id"] for u in client.get("/auth/").json()}
    assert {str(wa.id), str(wb.id), str(wn.id)} <= ids


def test_card_scan_marks_present_at_the_scanned_place(client, db):
    a, b = make_location(db, "Alpha"), make_location(db, "Beta")
    put_at(db, a, 12.9000, 77.5000)
    put_at(db, b, 12.9500, 77.6000)
    w1, w2, w3 = (make_user(db, "worker") for _ in range(3))
    act_as(make_user(db, "owner"))
    c1 = client.post(f"/people/users/{w1.id}/card").json()["card"]
    c2 = client.post(f"/people/users/{w2.id}/card").json()["card"]
    c3 = client.post(f"/people/users/{w3.id}/card").json()["card"]
    # an owner (global) scans anywhere
    ok = scan(client, c1, 12.9000, 77.5000)
    assert ok.status_code == 200, ok.text
    assert ok.json()["plant_unit_id"] == str(a.id)
    assert ok.json()["user_id"] == str(w1.id)
    # a place manager only where they cover
    act_as(place_manager(db, client, a))
    assert scan(client, c2, 12.9500, 77.6000).status_code == 403
    assert scan(client, c2, 12.9000, 77.5000).status_code == 200
    # unknown card
    assert scan(client, "nkm1.nope-nope-nope-nope", 12.9, 77.5).status_code == 404
    assert scan(client, "garbage-garbage", 12.9, 77.5).status_code == 404
    # re-issuing kills the old card; revoking kills the new one
    act_as(make_user(db, "owner"))
    new = client.post(f"/people/users/{w3.id}/card").json()["card"]
    assert scan(client, c3, 12.9, 77.5).status_code == 404
    assert client.delete(f"/people/users/{w3.id}/card").status_code == 204
    assert scan(client, new, 12.9, 77.5).status_code == 404


def test_cards_for_other_places_staff_cannot_be_issued_by_a_place_manager(client, db):
    a, b = make_location(db, "Alpha"), make_location(db, "Beta")
    wa, wb = make_user(db, "worker"), make_user(db, "worker")
    wa.plant_unit_id, wb.plant_unit_id = a.id, b.id
    db.commit()
    # card issuing is people:user:update, which only the owner role holds by default
    act_as(place_manager(db, client, a, role="owner"))
    assert client.post(f"/people/users/{wa.id}/card").status_code == 201
    assert client.post(f"/people/users/{wb.id}/card").status_code == 403
    act_as(make_user(db, "worker"))  # no right at all
    assert client.post(f"/people/users/{wa.id}/card").status_code == 403
    assert scan(client, "nkm1.whatever-whatever", 12.9, 77.5).status_code == 403
