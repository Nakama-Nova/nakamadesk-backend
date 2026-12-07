"""A phone is woken once when there is news for its person, and forgotten when it is gone."""

from datetime import timedelta

from app.core import push_loop
from app.models.push_device import PushDevice
from app.services import notification_service
from tests.test_iam import act_as, make_user, seeded  # noqa: F401

TOKEN = "phone-" + "a" * 40


def test_register_wake_and_forget(client, db, monkeypatch):
    owner = make_user(db, "owner")
    act_as(owner)
    assert (
        client.post("/notifications/devices", json={"token": TOKEN}).status_code == 204
    )
    news = {"on": True}
    monkeypatch.setattr(
        notification_service,
        "feed",
        lambda db_, user, since, limit=50: [{}] if news["on"] else [],
    )
    mine = db.query(PushDevice).filter(PushDevice.token == TOKEN)
    before = mine.one().checked_at
    mine.update({"checked_at": before - timedelta(minutes=5)})
    db.commit()

    sent = []
    push_loop.run_once(db, send=lambda t: sent.append(t) or True)
    assert TOKEN in sent and mine.one().checked_at > before - timedelta(minutes=5)

    news["on"] = False
    sent.clear()
    push_loop.run_once(db, send=lambda t: sent.append(t) or True)
    assert sent == []

    news["on"] = True
    push_loop.run_once(db, send=lambda t: t != TOKEN)  # Google: that phone is gone
    assert mine.count() == 0


def test_signing_out_stops_the_wakes_and_only_for_your_own_phone(client, db):
    first, second = make_user(db, "owner"), make_user(db, "manager")
    token = "phone-" + "b" * 40
    act_as(first)
    client.post("/notifications/devices", json={"token": token})
    act_as(second)
    client.post("/notifications/devices/remove", json={"token": token})
    assert db.get(PushDevice, token) is not None  # not theirs to remove
    act_as(first)
    client.post("/notifications/devices/remove", json={"token": token})
    db.expire_all()
    assert db.get(PushDevice, token) is None
