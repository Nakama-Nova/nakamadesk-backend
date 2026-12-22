"""Tests for active device session listing and token/session revocation."""

from app.main import app
from app.services import device_session_service
from tests.test_iam import act_as, make_user


def test_session_revocation_routes_registered():
    paths = list(app.openapi()["paths"].keys())
    assert any(p.endswith("/auth/sessions") for p in paths)
    assert any(p.endswith("/auth/sessions/{session_id}") for p in paths)
    assert any(p.endswith("/auth/logout-all") for p in paths)
    assert any(p.endswith("/auth/users/{user_id}/logout-all") for p in paths)


def test_list_revoke_one_and_logout_all(client, db):
    user = make_user(db, "owner")
    act_as(user)

    tok1 = device_session_service.start(db, user)
    tok2 = device_session_service.start(db, user)

    r_list = client.get("/auth/sessions")
    assert r_list.status_code == 200
    sessions = r_list.json()
    assert len(sessions) == 2

    sid1 = tok1.split(".", 1)[0]
    r_del = client.delete(f"/auth/sessions/{sid1}")
    assert r_del.status_code == 200

    # tok1 is now rejected by /auth/refresh, tok2 still works
    assert client.post("/auth/refresh", json={"refresh_token": tok1}).status_code == 401
    r_ref = client.post("/auth/refresh", json={"refresh_token": tok2})
    assert r_ref.status_code == 200
    tok2_new = r_ref.json()["refresh_token"]

    # logout-all revokes remaining sessions and bumps token_version
    prev_tv = user.token_version or 0
    r_all = client.post("/auth/logout-all")
    assert r_all.status_code == 200
    assert r_all.json()["revoked_sessions"] >= 1
    db.refresh(user)
    assert (user.token_version or 0) == prev_tv + 1
    assert (
        client.post("/auth/refresh", json={"refresh_token": tok2_new}).status_code
        == 401
    )
