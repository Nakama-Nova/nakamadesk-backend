from collections import namedtuple
from datetime import datetime, timedelta

from app.models.office import OwnerMail
from app.services import owner_alerts

Disk = namedtuple("Disk", "total used free")
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=owner_alerts.IST)


def run(db, monkeypatch, used, backup_age):
    class Store:
        def newest(self, prefix):
            return None if backup_age is None else NOW - backup_age

    monkeypatch.setattr(
        owner_alerts.shutil, "disk_usage", lambda p: Disk(100, used, 100 - used)
    )
    monkeypatch.setattr(owner_alerts.object_store, "get_store_or_none", Store)
    owner_alerts._server(db, NOW)
    return sorted(
        m.subject for m in db.query(OwnerMail).filter(OwnerMail.kind == "server")
    )


def test_a_healthy_server_sends_nothing(db, monkeypatch):
    assert run(db, monkeypatch, 40, timedelta(hours=6)) == []


def test_a_full_disk_and_a_stopped_backup_are_mailed_once_a_day(db, monkeypatch):
    expected = [
        "[Vriksha] Database backup has stopped",
        "[Vriksha] Server disk is 90% full",
    ]
    assert run(db, monkeypatch, 90, timedelta(hours=15)) == expected
    assert run(db, monkeypatch, 90, timedelta(hours=16)) == expected


def test_no_backup_at_all_is_mailed(db, monkeypatch):
    assert run(db, monkeypatch, 40, None) == ["[Vriksha] Database backup has stopped"]
