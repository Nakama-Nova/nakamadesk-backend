"""Mail to the owner: instant alerts and an evening digest.

Alerts are only queued where they happen, inside that change's own transaction, so a slow or
broken mail server never fails a bill. run_once() (called by the server every minute) sends
the queue, retrying with a growing wait, notices off-site attendance, and after 8 pm India
time writes the day's digest. A unique `dedupe` key keeps two server processes, or a retry,
from sending the same news twice.
"""

import logging
import shutil
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.activity import ActivityLog
from app.models.attendance import Attendance
from app.models.demolition import DemoBuilding, DemoCost, DemoDue, DemoPayment
from app.models.expense import Expense
from app.models.labour import CasualDay, CasualPayment
from app.models.office import OwnerMail
from app.models.plant_unit import PlantUnit
from app.models.sale import Sale
from app.models.sale_return import SaleReturn
from app.models.user import User
from app.services import email_service, object_store, shop_settings

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
DIGEST_HOUR = 20
GIVE_UP_AFTER = 8


def queue(db: Session, kind: str, subject: str, body: str, dedupe: str = None) -> bool:
    """Add a mail to the caller's transaction (the caller commits). False when this news
    is already queued or sent."""
    if dedupe and db.query(OwnerMail.id).filter(OwnerMail.dedupe == dedupe).first():
        return False
    db.add(
        OwnerMail(
            kind=kind,
            subject=f"[Vriksha] {subject}"[:200],
            body=body,
            dedupe=dedupe,
        )
    )
    db.flush()
    return True


def person(db: Session, user_id) -> str:
    u = db.get(User, user_id) if user_id else None
    return (u.full_name or u.username) if u else "someone"


def place(db: Session, place_id) -> str:
    p = db.get(PlantUnit, place_id) if place_id else None
    return p.name if p else "no place"


def now_words() -> str:
    return datetime.now(IST).strftime("%d %b %Y, %I:%M %p")


def digest(db: Session, day: date) -> str:
    """The day in India, in plain words."""
    start = datetime(day.year, day.month, day.day, tzinfo=IST)
    end = start + timedelta(days=1)
    utc = lambda d: d.astimezone(timezone.utc).replace(tzinfo=None)  # noqa: E731
    lines = [f"Day report for {day:%d %b %Y}", ""]

    bills = db.query(Sale).filter(
        Sale.created_at >= utc(start), Sale.created_at < utc(end)
    )
    live = [s for s in bills if (s.order_status or "completed") != "cancelled"]
    lines.append(
        f"Bills: {len(live)}, total Rs. {sum((s.total_amount or 0) for s in live):.2f}"
    )
    by_place: dict = {}
    for s in live:
        by_place[s.location_id] = by_place.get(s.location_id, 0) + (s.total_amount or 0)
    for pid, total in by_place.items():
        lines.append(f"  {place(db, pid)}: Rs. {total:.2f}")
    deleted = len(bills.all()) - len(live)
    returns = (
        db.query(func.count(SaleReturn.id), func.sum(SaleReturn.refund_amount))
        .filter(SaleReturn.created_at >= start, SaleReturn.created_at < end)
        .one()
    )
    lines.append(f"Deleted bills: {deleted}")
    lines.append(f"Returns: {returns[0]}, refunded Rs. {returns[1] or 0:.2f}")
    spent = (
        db.query(func.sum(Expense.amount))
        .filter(Expense.spent_on == day, Expense.voided_at.is_(None))
        .scalar()
    )
    lines.append(f"Expenses: Rs. {spent or 0:.2f}")
    present = (
        db.query(func.count(Attendance.id))
        .filter(Attendance.date == day, Attendance.status == "present")
        .scalar()
    )
    coolies = (
        db.query(func.count(CasualDay.id), func.sum(CasualDay.amount))
        .filter(CasualDay.work_date == day)
        .one()
    )
    paid = (
        db.query(func.sum(CasualPayment.amount))
        .filter(CasualPayment.paid_on == day, CasualPayment.voided_at.is_(None))
        .scalar()
    )
    lines.append(f"Staff marked present: {present}")
    lines.append(
        f"Coolies: {coolies[0]} marked (Rs. {coolies[1] or 0:.2f}), paid today Rs. {paid or 0:.2f}"
    )
    for label, model, column in (
        ("Demolition payments", DemoPayment, DemoPayment.paid_on),
        ("Demolition costs", DemoCost, DemoCost.spent_on),
    ):
        total = (
            db.query(func.sum(model.amount))
            .filter(column == day, model.voided_at.is_(None))
            .scalar()
        )
        if total:
            lines.append(f"{label}: Rs. {total:.2f}")
    actions = db.query(ActivityLog).filter(
        ActivityLog.at >= start, ActivityLog.at < end
    )
    refused = actions.filter(ActivityLog.status >= 400).count()
    lines.append(
        f"Actions recorded: {actions.count()}, of which refused or failed: {refused}"
    )
    return "\n".join(lines)


def _off_site(db: Session) -> None:
    """Attendance marked away from any place since yesterday: one mail each."""
    from app.services import notification_service  # late: it imports much

    owner = (
        db.query(User).filter(User.role == "owner", User.is_active.is_(True)).first()
    )
    if not owner:
        return
    since = notification_service.now_utc() - timedelta(days=1)
    for event in notification_service._off_site_events(db, owner, since, 50):
        queue(
            db,
            "off_site",
            event["title"],
            f"{event['title']}\n{event['body']}",
            dedupe=f"offsite:{event['id']}",
        )


REMIND_DAYS = 3


def _instalments(db: Session, today: date) -> None:
    """One mail when an instalment comes within three days, and one when it is overdue.
    Money paid for the contract covers the oldest instalments first."""
    buildings = db.query(DemoBuilding).filter(DemoBuilding.status != "closed")
    for b in buildings:
        dues = (
            db.query(DemoDue)
            .filter(DemoDue.building_id == b.id)
            .order_by(DemoDue.due_date)
            .all()
        )
        if not dues:
            continue
        covered = (
            db.query(func.coalesce(func.sum(DemoPayment.amount), 0))
            .filter(
                DemoPayment.building_id == b.id,
                DemoPayment.purpose == "price",
                DemoPayment.voided_at.is_(None),
            )
            .scalar()
        )
        for due in dues:
            owed = max(due.amount - covered, 0)
            covered = max(covered - due.amount, 0)
            days = (due.due_date - today).days
            if owed <= 0 or days > REMIND_DAYS:
                continue
            late = days < 0
            verb = "to pay" if b.direction == "we_pay" else "to collect"
            when = (
                f"was due on {due.due_date:%d %b}"
                if late
                else f"is due on {due.due_date:%d %b}"
            )
            queue(
                db,
                "instalment",
                f"{b.code}: Rs. {owed:.2f} {verb} {'(overdue)' if late else 'soon'}",
                f"{b.code} {b.name}\nRs. {owed:.2f} {verb}; it {when}.\n{due.note or ''}",
                dedupe=f"due:{due.id}:{'late' if late else 'soon'}",
            )


DISK_FULL_PERCENT = 85
# Dumps are made every 6 hours, so this is two missed in a row.
BACKUP_STALE = timedelta(hours=14)


def _server(db: Session, now: datetime) -> None:
    """The server's own health: disk nearly full, database backups stopped. One mail a day
    each while it lasts. A server that is down cannot mail: .github/workflows/uptime.yml
    watches for that from outside."""
    disk = shutil.disk_usage("/")
    percent = round(100 * disk.used / disk.total)
    if percent >= DISK_FULL_PERCENT:
        queue(
            db,
            "server",
            f"Server disk is {percent}% full",
            f"The server's disk is {percent}% full, {disk.free / 1e9:.1f} GB free.\n"
            "When it fills up, billing stops working. Ask for it to be cleared.",
            dedupe=f"disk:{now.date()}",
        )
    store = object_store.get_store_or_none()
    if not store:
        return
    last = store.newest("db/")
    if last and now - last < BACKUP_STALE:
        return
    when = f"{last.astimezone(IST):%d %b, %I:%M %p}" if last else "never"
    queue(
        db,
        "server",
        "Database backup has stopped",
        f"Last database backup: {when}. One should be made every 6 hours.\n"
        "The shop still works, but newer data has no backup. Ask for it to be checked.",
        dedupe=f"backup:{now.date()}",
    )


def send_pending(db: Session, limit: int = 20) -> int:
    now = datetime.now(timezone.utc)
    rows = (
        db.query(OwnerMail)
        .filter(
            OwnerMail.sent_at.is_(None),
            OwnerMail.attempts < GIVE_UP_AFTER,
            (OwnerMail.try_after.is_(None)) | (OwnerMail.try_after <= now),
        )
        .order_by(OwnerMail.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
        .all()
    )
    to = shop_settings.value(db, "alerts", "alert_email")
    sent = 0
    for row in rows:
        try:
            email_service.send(to, row.subject, row.body)
            row.sent_at = now
            sent += 1
        except Exception as exc:  # any mail failure: keep it and try later
            row.attempts += 1
            row.try_after = now + timedelta(minutes=2**row.attempts)
            row.last_error = str(exc)[:300]
            logger.warning("An alert mail could not be sent: %s", exc)
    db.commit()
    return sent


def run_once(db: Session, now: datetime = None) -> None:
    now = (now or datetime.now(IST)).astimezone(IST)
    for step in (
        lambda: _off_site(db),
        # In the first minutes of each hour: listing the backups costs a little.
        lambda: now.minute < 5 and _server(db, now),
        lambda: now.hour >= 8 and _instalments(db, now.date()),
        lambda: now.hour >= DIGEST_HOUR
        and queue(
            db,
            "digest",
            f"Day report {now:%d %b}",
            digest(db, now.date()),
            dedupe=f"digest:{now.date()}",
        ),
    ):
        try:
            step()
            db.commit()
        except IntegrityError:  # another process queued it first
            db.rollback()
        except Exception:
            db.rollback()
            logger.exception("An owner alert could not be prepared")
    send_pending(db)
