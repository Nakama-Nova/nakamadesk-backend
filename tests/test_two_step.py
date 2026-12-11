"""Two-step sign-in with an authenticator app."""

import time
import uuid

import pytest

from app.core import ratelimit
from app.services import auth_service, two_step_service
from tests.test_iam import act_as, make_user, seeded  # noqa: F401

PASSWORD = "Teak-and-rose-9"


@pytest.fixture(autouse=True)
def fresh_limits():
    ratelimit.reset()
    yield
    ratelimit.reset()


def test_the_codes_are_the_standard_ones():
    # RFC 6238 test key "12345678901234567890", at 59 seconds
    assert two_step_service.code_at("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 1) == "287082"


def person(db, role="manager"):
    user = make_user(db, role)
    user.password_hash = auth_service.hash_password(PASSWORD)
    db.commit()
    return user


def login(client, user, otp=None):
    data = {"username": user.username, "password": PASSWORD}
    if otp:
        data["otp"] = otp
    return client.post(
        "/auth/login",
        data=data,
        headers={"X-Forwarded-For": f"10.0.{uuid.uuid4().int % 250}.1"},
    )


def code(secret, ahead=0):
    return two_step_service.code_at(secret, int(time.time()) // 30 + ahead)


def switch_on(client, user):
    act_as(user)
    made = client.post("/auth/me/two-step/setup", json={"password": PASSWORD})
    assert made.status_code == 200, made.text
    secret = made.json()["secret"]
    assert made.json()["qr"] and secret in made.json()["otpauth_url"]
    done = client.post("/auth/me/two-step/enable", json={"code": code(secret, -1)})
    assert done.status_code == 200, done.text
    return secret, done.json()["recovery_codes"]


def test_the_password_alone_is_not_enough_once_it_is_on(client, db):
    user = person(db)
    assert login(client, user).status_code == 200  # off: as before
    secret, recovery = switch_on(client, user)

    asked = login(client, user)
    assert asked.status_code == 401
    assert asked.json()["detail"] == two_step_service.CODE_NEEDED
    assert login(client, user, "000000x").status_code == 401

    now = code(secret)
    assert login(client, user, now).status_code == 200
    assert login(client, user, now).status_code == 401  # a code works once

    assert login(client, user, recovery[0]).status_code == 200
    assert login(client, user, recovery[0]).status_code == 401  # and a recovery one


def test_setup_needs_the_password_and_a_right_code(client, db):
    act_as(person(db))
    wrong = client.post("/auth/me/two-step/setup", json={"password": "no"})
    assert wrong.status_code == 400
    client.post("/auth/me/two-step/setup", json={"password": PASSWORD})
    bad = client.post("/auth/me/two-step/enable", json={"code": "abc"})
    assert bad.status_code == 400


def test_the_owner_can_turn_it_off_for_a_lost_phone(client, db):
    worker, owner = person(db), person(db, "owner")
    switch_on(client, worker)
    act_as(person(db))
    assert client.post(f"/auth/users/{worker.id}/two-step/off").status_code == 403
    act_as(owner)
    assert client.post(f"/auth/users/{worker.id}/two-step/off").status_code == 200
    db.expire_all()
    assert login(client, worker).status_code == 200
