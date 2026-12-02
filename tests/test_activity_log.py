"""The activity log: sign-ins and changes are written with who, what, device and place; looking
and strangers are not; only the owner reads it."""

from datetime import datetime, timedelta, timezone

from app.models.activity import ActivityLog
from app.services import auth_service
from tests.test_iam import act_as, make_user, seeded  # noqa: F401
from tests.test_locations_stock import make_location

PASSWORD = "Correct-horse-9"
DEVICE = {"X-Device-Id": "pc-counter-1", "X-Device-Name": "Counter PC"}
IST = timezone(timedelta(hours=5, minutes=30))


def real_user(db, role="owner"):
    u = make_user(db, role)
    u.password_hash = auth_service.hash_password(PASSWORD)
    db.commit()
    return u


def sign_in(c, user, password=PASSWORD, headers=None):
    return c.post(
        "/auth/login",
        data={"username": user.username, "password": password},
        headers=headers or {},
    )


def mine(db, user):
    db.expire_all()
    return (
        db.query(ActivityLog)
        .filter(ActivityLog.who == user.username)
        .order_by(ActivityLog.at)
        .all()
    )


def bearer(c, user, **extra):
    token = sign_in(c, user, headers=extra.get("headers")).json()["access_token"]
    return {"Authorization": f"Bearer {token}", **(extra.get("headers") or {})}


def test_sign_ins_good_and_bad_are_written_without_the_password(client, db):
    u = real_user(db)
    assert sign_in(client, u, "wrong-guess").status_code == 401
    assert sign_in(client, u, headers=DEVICE).status_code == 200
    rows = mine(db, u)
    assert [(r.action, r.status) for r in rows] == [("Login", 401), ("Login", 200)]
    assert rows[1].user_id == u.id and rows[1].device_name == "Counter PC"
    kept = " ".join(
        str(getattr(r, c.name)) for r in rows for c in ActivityLog.__table__.columns
    )
    assert "wrong-guess" not in kept and PASSWORD not in kept


def test_a_change_is_written_with_the_route_the_device_and_its_place(client, db):
    u = real_user(db)
    yard = make_location(db, "Yard")
    h = bearer(client, u, headers=DEVICE)
    r = client.put(
        "/activity/devices/pc-counter-1", json={"place_id": str(yard.id)}, headers=h
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/timber/species",
        json={"name": f"Teak {u.username}"},
        headers={**h, "X-Lat": "13.44", "X-Lon": "79.55"},
    )
    assert r.status_code == 201, r.text
    row = mine(db, u)[-1]
    assert row.action == "Add species" and row.path == "/timber/species"
    assert row.place_id == yard.id and float(row.latitude) == 13.44


def test_looking_is_not_written_and_neither_are_strangers(client, db):
    u = real_user(db)
    h = bearer(client, u)
    before = len(mine(db, u))
    assert client.get("/timber/species", headers=h).status_code == 200
    assert len(mine(db, u)) == before
    total = db.query(ActivityLog).count()
    client.post("/timber/species", json={"name": "x"})  # not signed in
    db.expire_all()
    assert db.query(ActivityLog).count() == total


def test_a_refused_action_is_written_too(client, db):
    u = real_user(db, "worker")
    h = bearer(client, u)
    assert (
        client.post("/timber/species", json={"name": "No"}, headers=h).status_code
        == 403
    )
    assert mine(db, u)[-1].status == 403


def test_the_owner_reads_it_by_day_person_and_word(client, db):
    u = real_user(db)
    sign_in(client, u, headers={**DEVICE, "X-Lat": "nan", "X-Lon": "500"})
    assert mine(db, u)[-1].latitude is None  # nonsense positions are dropped
    act_as(make_user(db, "owner"))
    today = datetime.now(IST).date().isoformat()
    got = client.get(
        "/activity/", params={"day": today, "user_id": str(u.id), "q": "log"}
    ).json()
    assert got and all(x["who"] == u.username for x in got)
    assert client.get("/activity/", params={"day": "2001-01-01"}).json() == []
    assert any(
        d["device_id"] == "pc-counter-1" for d in client.get("/activity/devices").json()
    )


def test_only_the_owner_may_read_it(client, db):
    act_as(make_user(db, "manager"))
    assert client.get("/activity/").status_code == 403
    assert client.put("/activity/devices/x", json={}).status_code == 403


def test_what_was_sent_is_kept_with_secrets_blanked(client, db):
    u = real_user(db)
    h = bearer(client, u)
    name = f"Sal {u.username}"
    r = client.post(
        "/timber/species",
        json={"name": name, "password": "hunter2", "remark": "x" * 500},
        headers=h,
    )
    assert r.status_code == 201, r.text
    kept = mine(db, u)[-1].details
    assert (
        kept["name"] == name and kept["password"] == "***" and len(kept["remark"]) < 210
    )
    assert [r.details for r in mine(db, u) if r.action == "Login"] == [None]


def test_long_values_and_lists_are_cut():
    from app.core.activity import scrub

    out = scrub(
        {
            "items": list(range(50)),
            "api_token": "abc",
            "card_code": "1",
            "lot_code": "TL-1",
        }
    )
    assert (
        len(out["items"]) == 21
        and out["api_token"] == "***"
        and out["card_code"] == "***"
    )
    assert out["lot_code"] == "TL-1"


def test_the_app_reports_screens_and_signing_out(client, db):
    u = real_user(db, "worker")
    h = bearer(client, u)
    assert (
        client.post(
            "/activity/seen", json={"event": "screen", "screen": "New Bill"}, headers=h
        ).status_code
        == 204
    )
    assert (
        client.post("/activity/seen", json={"event": "sign_out"}, headers=h).status_code
        == 204
    )
    assert [r.action for r in mine(db, u)][-2:] == ["Opened New Bill", "Signed out"]
    assert (
        client.post("/activity/seen", json={"event": "other"}, headers=h).status_code
        == 422
    )
