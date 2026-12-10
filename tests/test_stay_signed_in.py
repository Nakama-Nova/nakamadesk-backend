"""A device stays signed in with a rotating refresh token."""

import uuid
from datetime import timedelta

from app.core.security import verify_token
from app.models.device_session import DeviceSession

PASSWORD = "a-long-test-password"


def new_person(auth_client):
    name = f"stay-{uuid.uuid4().hex[:8]}"
    made = auth_client.post(
        "/auth/register",
        json={
            "username": name,
            "email": f"{name}@example.com",
            "password": PASSWORD,
            "role": "sales",
        },
    )
    assert made.status_code == 200, made.text
    return made.json()


def sign_in(client, person):
    got = client.post(
        "/auth/login", data={"username": person["username"], "password": PASSWORD}
    )
    assert got.status_code == 200, got.text
    return got.json()["refresh_token"]


def renew(client, token):
    return client.post("/auth/refresh", json={"refresh_token": token})


def test_the_token_renews_the_sign_in_and_changes_each_time(client, auth_client):
    person = new_person(auth_client)
    first = sign_in(client, person)
    got = renew(client, first)
    assert got.status_code == 200, got.text
    second = got.json()["refresh_token"]
    assert second != first
    assert verify_token(got.json()["access_token"])["sub"] == person["id"]
    # the reply was lost, or two threads asked at once: the same answer again
    assert renew(client, first).json()["refresh_token"] == second
    assert renew(client, second).status_code == 200


def test_a_copied_old_token_ends_the_session(client, auth_client):
    first = sign_in(client, new_person(auth_client))
    second = renew(client, first).json()["refresh_token"]
    third = renew(client, second).json()["refresh_token"]
    assert renew(client, first).status_code == 401  # two steps old
    assert renew(client, third).status_code == 401  # so everybody is out


def test_sign_out_and_a_switched_off_account_end_it(client, auth_client):
    person = new_person(auth_client)
    token, other = sign_in(client, person), sign_in(client, person)
    client.post("/auth/logout", json={"refresh_token": token})
    assert renew(client, token).status_code == 401
    other = renew(client, other).json()["refresh_token"]  # the other device stays
    off = auth_client.patch(f"/auth/users/{person['id']}", json={"is_active": False})
    assert off.status_code == 200, off.text
    assert renew(client, other).status_code == 401
    assert renew(client, "nonsense").status_code == 401


def test_thirty_days_unused_signs_out(client, auth_client, db):
    token = sign_in(client, new_person(auth_client))
    row = db.get(DeviceSession, uuid.UUID(token.split(".")[0]))
    row.used_at = row.used_at - timedelta(days=31)
    db.commit()
    assert renew(client, token).status_code == 401
