"""The owner's view of the Google Drive backup (deploy/aws/drive-backup.sh does the copying)."""

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.backup_run import BackupRun

IST = timezone(timedelta(hours=5, minutes=30))
# India time; the same moments as deploy/aws/nakama-drive-backup.timer
TIMES = ((6, 0), (12, 0), (18, 0), (23, 30))
STUCK = timedelta(hours=2)  # a run still "running" after this never finished
FINISHED = ("ok", "failed", "shrunk")


def next_time(now: datetime) -> datetime:
    now = now.astimezone(IST)
    for days in (0, 1):
        for hour, minute in TIMES:
            at = (now + timedelta(days=days)).replace(
                hour=hour, minute=minute, second=0, microsecond=0
            )
            if at > now:
                return at
    raise AssertionError("TIMES is empty")


def _aware(at: Optional[datetime]) -> Optional[datetime]:
    return at if at is None or at.tzinfo else at.replace(tzinfo=timezone.utc)


def _latest(db: Session, *statuses: str) -> Optional[BackupRun]:
    return (
        db.query(BackupRun)
        .filter(BackupRun.status.in_(statuses))
        .order_by(BackupRun.id.desc())
        .first()
    )


def _pending(db: Session, now: datetime) -> bool:
    if _latest(db, "requested"):
        return True
    running = _latest(db, "running")
    return bool(running and now - _aware(running.started_at) < STUCK)


def _warning(good, last, now: datetime) -> Optional[str]:
    if last and last.status == "shrunk":
        return (
            "The last database copy was much smaller than the one before, so the good copy "
            "was kept. Check that no records are missing."
        )
    if last and last.status == "failed":
        return "The last backup failed."
    if not good:
        return "No backup has been recorded yet."
    if now - _aware(good.finished_at) > timedelta(hours=24):
        return "The last good backup is more than a day old."
    return None


def status(db: Session) -> dict:
    now = datetime.now(timezone.utc)
    good, last = _latest(db, "ok"), _latest(db, *FINISHED)
    return {
        "last_good": good
        and {
            "finished_at": _aware(good.finished_at),
            "db_bytes": good.db_bytes,
            "files_count": good.files_count,
        },
        "next_at": next_time(now),
        "pending": _pending(db, now),
        "warning": _warning(good, last, now),
    }


def request(db: Session, username: str) -> dict:
    now = datetime.now(timezone.utc)
    if not _pending(db, now):
        db.add(BackupRun(status="requested", requested_at=now, requested_by=username))
        db.commit()
    return status(db)
