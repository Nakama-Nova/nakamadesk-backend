"""Staff credentials (QR and RFID chip), readers, and the scan a reader posts."""

from datetime import datetime, timezone

import pytest

from app.models.access import AccessEvent, StaffCredential
from app.models.attendance import Attendance
from app.services import staff_card_service as cards
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location, only_my_locations  # noqa: F401


def setup_reader(client, db, name="Gate"):
    place = make_location(db, "Gate")
    act_as(make_user(db, "owner"))
    r = client.post(
        "/access/readers",
        json={"name": f"{name}-{place.id}", "plant_unit_id": str(place.id)},
    )
    assert r.status_code == 201, r.text
    return place, r.json()


def scan(client, token, kind, credential):
    return client.post(
        "/access/scan",
        json={"kind": kind, "credential": credential},
        headers={"X-Reader-Token": token},
    )


def today_rows(db, user):
    db.expire_all()
    return (
        db.query(Attendance)
        .filter(
            Attendance.user_id == user.id,
            Attendance.date == datetime.now(timezone.utc).date(),
        )
        .all()
    )


def test_uid_formats_are_one_chip():
    assert (
        cards.normalise_uid("04:A3:1f:9b")
        == cards.normalise_uid("04a31f9b")
        == "04A31F9B"
    )
    with pytest.raises(ValueError):
        cards.normalise_uid("xyz")


def test_a_chip_marks_attendance_at_the_readers_place_once_a_day(client, db):
    place, reader = setup_reader(client, db)
    worker = make_user(db, "worker")
    act_as(make_user(db, "owner"))
    assert (
        client.post(
            f"/people/users/{worker.id}/credentials/rfid",
            json={"uid": "04:A3:1F:9B:22"},
        ).status_code
        == 201
    )
    first = scan(client, reader["token"], "rfid", "04a31f9b22")
    assert first.status_code == 200 and first.json()["result"] == "marked"
    rows = today_rows(db, worker)
    assert (
        len(rows) == 1
        and rows[0].plant_unit_id == place.id
        and rows[0].location_status == "on_site"
    )
    again = scan(client, reader["token"], "rfid", "04A31F9B22")
    assert (
        again.json()["result"] == "already_marked" and len(today_rows(db, worker)) == 1
    )


def test_a_qr_card_works_the_same_way(client, db):
    place, reader = setup_reader(client, db)
    worker = make_user(db, "worker")
    act_as(make_user(db, "owner"))
    code = client.post(f"/people/users/{worker.id}/card").json()["card"]
    assert scan(client, reader["token"], "qr", code).json()["result"] == "marked"
    # a new card replaces the old: the old one is "revoked", the new one is live
    new = client.post(f"/people/users/{worker.id}/card").json()["card"]
    assert scan(client, reader["token"], "qr", code).json()["result"] == "revoked"
    assert scan(client, reader["token"], "qr", new).json()["result"] == "already_marked"


def test_unknown_revoked_and_switched_off_people_are_told_apart_and_logged(client, db):
    place, reader = setup_reader(client, db)
    worker, gone = make_user(db, "worker"), make_user(db, "worker")
    act_as(make_user(db, "owner"))
    chip = client.post(
        f"/people/users/{worker.id}/credentials/rfid", json={"uid": "AA11BB22CC"}
    ).json()
    client.post(f"/people/users/{gone.id}/credentials/rfid", json={"uid": "DD33EE44FF"})
    assert (
        scan(client, reader["token"], "rfid", "0102030405").json()["result"]
        == "unknown"
    )
    assert (
        scan(client, reader["token"], "qr", "not-a-card").json()["result"] == "unknown"
    )
    assert (
        client.delete(f"/people/users/{worker.id}/credentials/{chip['id']}").status_code
        == 204
    )
    assert (
        scan(client, reader["token"], "rfid", "AA11BB22CC").json()["result"]
        == "revoked"
    )
    gone.is_active = False
    db.commit()
    assert (
        scan(client, reader["token"], "rfid", "DD33EE44FF").json()["result"]
        == "inactive"
    )
    assert today_rows(db, worker) == [] and today_rows(db, gone) == []
    log = client.get("/access/events", params={"limit": 20}).json()
    mine = [e["result"] for e in log if e["reader_id"] == reader["id"]]
    assert set(mine) >= {"unknown", "revoked", "inactive"}


def test_a_chip_belongs_to_one_person_until_it_is_cancelled(client, db):
    a, b = make_user(db, "worker"), make_user(db, "worker")
    act_as(make_user(db, "owner"))
    uid = "BEEF00112233"
    first = client.post(f"/people/users/{a.id}/credentials/rfid", json={"uid": uid})
    assert first.status_code == 201
    assert (
        client.post(
            f"/people/users/{b.id}/credentials/rfid", json={"uid": uid}
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/people/users/{a.id}/credentials/rfid", json={"uid": "zz"}
        ).status_code
        == 422
    )
    assert (
        client.delete(
            f"/people/users/{a.id}/credentials/{first.json()['id']}"
        ).status_code
        == 204
    )
    assert (
        client.post(
            f"/people/users/{b.id}/credentials/rfid", json={"uid": uid}
        ).status_code
        == 201
    )
    listed = client.get(f"/people/users/{b.id}/credentials").json()
    assert [c["kind"] for c in listed] == ["rfid"] and "hash" not in listed[0]
    # someone else's credential cannot be cancelled through this person
    assert (
        client.delete(f"/people/users/{a.id}/credentials/{listed[0]['id']}").status_code
        == 404
    )


def test_the_reader_token_is_the_only_way_in(client, db):
    place, reader = setup_reader(client, db)
    assert scan(client, "nkr1.wrong", "rfid", "0102030405").status_code == 401
    assert (
        client.post(
            "/access/scan", json={"kind": "rfid", "credential": "0102030405"}
        ).status_code
        == 401
    )
    act_as(make_user(db, "owner"))
    off = client.post(f"/access/readers/{reader['id']}/switch", params={"on": "false"})
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert scan(client, reader["token"], "rfid", "0102030405").status_code == 401
    client.post(f"/access/readers/{reader['id']}/switch", params={"on": "true"})
    assert scan(client, reader["token"], "rfid", "0102030405").status_code == 200


def test_only_the_owner_manages_readers_and_the_token_is_not_kept(client, db):
    place, reader = setup_reader(client, db)
    assert reader["token"].startswith("nkr1.")
    listed = client.get("/access/readers").json()
    assert all("token" not in r for r in listed)
    for role in ("manager", "sales", "worker"):
        act_as(make_user(db, role))
        assert client.get("/access/readers").status_code == 403
        assert client.get("/access/events").status_code == 403
        assert (
            client.post(
                "/access/readers", json={"name": "x", "plant_unit_id": str(place.id)}
            ).status_code
            == 403
        )


def test_only_places_in_use_and_unique_names(client, db):
    place, reader = setup_reader(client, db)
    off = make_location(db, "Closed", active=False)
    act_as(make_user(db, "owner"))
    assert (
        client.post(
            "/access/readers", json={"name": "Z", "plant_unit_id": str(off.id)}
        ).status_code
        == 422
    )
    dup = client.post(
        "/access/readers", json={"name": reader["name"], "plant_unit_id": str(place.id)}
    )
    assert dup.status_code == 409


def test_secrets_are_stored_hashed(client, db):
    worker = make_user(db, "worker")
    act_as(make_user(db, "owner"))
    code = client.post(f"/people/users/{worker.id}/card").json()["card"]
    client.post(
        f"/people/users/{worker.id}/credentials/rfid", json={"uid": "CAFE12345678"}
    )
    db.expire_all()
    rows = db.query(StaffCredential).filter(StaffCredential.user_id == worker.id).all()
    assert {r.kind for r in rows} == {"qr", "rfid"}
    assert all(code not in r.hash and "CAFE12345678" not in r.hash for r in rows)
    assert db.query(AccessEvent).count() >= 0
