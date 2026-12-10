"""The owner's view of the Drive backup: what ran, what is due, and asking for one now."""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.models.backup_run import BackupRun
from app.services import backup_service
from tests.test_iam import act_as, make_user, seeded  # noqa: F401

IST = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture(autouse=True)
def no_runs(db):
    db.query(BackupRun).delete()
    db.commit()


def ran(db, status="ok", hours_ago=1, **kw):
    at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    run = BackupRun(status=status, started_at=at, finished_at=at, **kw)
    db.add(run)
    db.commit()
    return run


def test_only_the_owner_may_look_or_ask(client, db):
    for role in ("manager", "sales", "accountant", "worker"):
        act_as(make_user(db, role))
        assert client.get("/backup/status").status_code == 403, role
        assert client.post("/backup/request").status_code == 403, role
    act_as(make_user(db, "owner"))
    assert client.get("/backup/status").status_code == 200


def test_a_good_backup_is_shown_with_no_warning(client, db):
    act_as(make_user(db, "owner"))
    ran(db, db_bytes=400_000, files_count=40)
    got = client.get("/backup/status").json()
    assert got["last_good"]["db_bytes"] == 400_000
    assert got["last_good"]["files_count"] == 40
    assert got["warning"] is None and got["pending"] is False
    assert datetime.fromisoformat(got["next_at"]) > datetime.now(timezone.utc)


@pytest.mark.parametrize(
    "runs, words",
    [
        ([], "No backup"),
        ([("ok", 25)], "more than a day"),
        ([("ok", 8), ("failed", 1)], "failed"),
        ([("ok", 8), ("shrunk", 1)], "much smaller"),
    ],
)
def test_what_is_wrong_is_said(client, db, runs, words):
    act_as(make_user(db, "owner"))
    for status, hours in runs:
        ran(db, status, hours)
    assert words in client.get("/backup/status").json()["warning"]


def test_asking_twice_makes_one_request(client, db):
    owner = make_user(db, "owner")
    act_as(owner)
    assert client.post("/backup/request").json()["pending"] is True
    assert client.post("/backup/request").json()["pending"] is True
    db.expire_all()
    rows = db.query(BackupRun).all()
    assert [(r.status, r.requested_by) for r in rows] == [("requested", owner.username)]


def test_a_run_that_never_finished_does_not_block_a_new_one(client, db):
    act_as(make_user(db, "owner"))
    old = datetime.now(timezone.utc) - timedelta(hours=3)
    db.add(BackupRun(status="running", started_at=old))
    db.commit()
    assert client.get("/backup/status").json()["pending"] is False
    assert client.post("/backup/request").json()["pending"] is True


def test_the_next_time_shown_follows_the_servers_timer():
    timer = Path(__file__).parents[1] / "deploy/aws/nakama-drive-backup.timer"
    utc = re.findall(r"^OnCalendar=\*-\*-\* (\d\d):(\d\d):00$", timer.read_text(), re.M)
    in_india = sorted(
        datetime(2026, 1, 1, int(h), int(m), tzinfo=timezone.utc)
        .astimezone(IST)
        .strftime("%H:%M")
        for h, m in utc
    )
    assert in_india == [f"{h:02d}:{m:02d}" for h, m in backup_service.TIMES]


def test_next_time_rolls_over_to_tomorrow():
    late = datetime(2026, 12, 8, 23, 45, tzinfo=IST)
    assert backup_service.next_time(late) == datetime(2026, 12, 9, 6, 0, tzinfo=IST)
    assert backup_service.next_time(late.replace(hour=11, minute=0)).hour == 12
