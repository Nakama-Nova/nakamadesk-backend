"""Tests for Smart Activity: MFA unlock gate, batch/single delete, and owner edit/delete vanish."""

import base64
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.core import activity as activity_mw
from app.models.activity import ActivityLog
from app.services import two_step_service
from tests.test_iam import act_as, make_user


def _enable_totp(db, user) -> str:
    raw_secret = base64.b32encode(b"12345678901234567890").decode()
    user.totp_secret = two_step_service._cipher().encrypt(raw_secret.encode()).decode()
    user.totp_enabled_at = datetime.now(timezone.utc)
    user.totp_last_step = 0
    db.commit()
    return raw_secret


def test_activity_requires_mfa_when_enabled_and_allows_delete(client, db):
    owner = make_user(db, "owner")
    secret = _enable_totp(db, owner)
    act_as(owner)

    row = ActivityLog(
        id=uuid4(),
        at=datetime.now(timezone.utc),
        user_id=owner.id,
        who=owner.username,
        action="Create item",
        method="POST",
        path="/items/",
        target="item-123",
        status=200,
    )
    db.add(row)
    db.commit()

    # Blocked without X-Activity-Token
    assert client.get("/activity/").status_code == 403

    # Wrong MFA code fails
    assert client.post("/activity/unlock", json={"code": "000000"}).status_code == 401

    # Valid TOTP code unlocks
    code = two_step_service.code_at(
        secret, int(time.time()) // two_step_service.STEP_SECONDS
    )
    r_unlock = client.post("/activity/unlock", json={"code": code})
    assert r_unlock.status_code == 200
    tok = r_unlock.json()["token"]

    r_list = client.get("/activity/", headers={"X-Activity-Token": tok})
    assert r_list.status_code == 200
    assert any(x["id"] == str(row.id) for x in r_list.json())

    # Owner can vanish selected rows
    row_id = row.id
    r_del = client.post(
        "/activity/delete-batch",
        json={"ids": [str(row_id)]},
        headers={"X-Activity-Token": tok},
    )
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] == 1
    db.expire_all()
    assert db.get(ActivityLog, row_id) is None


def test_owner_edit_or_delete_not_logged_and_vanishes_target(db):
    owner = make_user(db, "owner")
    req = SimpleNamespace(
        method="DELETE",
        url=SimpleNamespace(path="/items/abc-1"),
        scope={"route": SimpleNamespace(path="/items/{item_id}", name="delete_item")},
        path_params={"item_id": "abc-1"},
        headers={},
        client=SimpleNamespace(host="127.0.0.1"),
        state=SimpleNamespace(
            actor_id=owner.id, actor_name=owner.username, actor_role="owner"
        ),
    )
    assert activity_mw.describe(req, 200, None) is None

    # Staff edit/delete IS still logged
    req_staff = SimpleNamespace(
        method="DELETE",
        url=SimpleNamespace(path="/items/abc-1"),
        scope={"route": SimpleNamespace(path="/items/{item_id}", name="delete_item")},
        path_params={"item_id": "abc-1"},
        headers={},
        client=SimpleNamespace(host="127.0.0.1"),
        state=SimpleNamespace(
            actor_id=owner.id, actor_name="staff1", actor_role="manager"
        ),
    )
    assert activity_mw.describe(req_staff, 200, None) is not None
