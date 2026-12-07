"""
What staff should be told about, worked out from the shop's own records.

There is no notifications table and no push service: the phone app and the desktop ask
"what happened since <time>?" every minute or so and show what is new. Each item has a
stable id (order:<uuid>), so a client that asks twice never shows the same thing twice.

Who is told what:
  owner, manager  new website orders, money received on an order, stock running low,
                  finished or failed 3D scans (a manager not for restoration scans)
  sales           new website orders
  artisan         finished or failed 3D scans (their own work)
  whoever may approve    a demolition agreement waiting for approval (its drafter: the answer)
  anyone with people reporting to them (the owner: everyone)
                  a person checked in or out away from every plant unit
  everyone with the task board
                  a task given to them, a comment on their task, and (to whoever
                  made it; for blocked or review the assignee's manager too) a task
                  blocked, ready for review or done
Everyone else gets nothing.
"""

from datetime import datetime, timedelta, timezone
from typing import Dict, List

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.iam import service as iam
from app.models.attendance import Attendance
from app.models.demolition import DemoAgreement
from app.models.enums import UserRole
from app.models.inventory_movement import InventoryMovement
from app.models.item import Item
from app.models.journal import JournalPost
from app.models.order import Order
from app.models.order_payment import OrderPayment
from app.models.restoration import RestorationProject
from app.models.scan_job import ScanJob
from app.models.task import Task, TaskEvent
from app.models.user import User
from app.services import plant_unit_service, team_service

MAX_LOOKBACK = timedelta(days=3)  # a phone switched off for a week is not flooded
MONEY_ROLES = (UserRole.OWNER, UserRole.MANAGER)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def clamp_since(since: datetime) -> datetime:
    """A usable start time: in UTC, not in the future, not more than MAX_LOOKBACK ago."""
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    since = since.astimezone(timezone.utc)
    now = now_utc()
    return max(min(since, now), now - MAX_LOOKBACK)


def _naive(dt: datetime) -> datetime:
    """For columns stored without a time zone (they hold UTC)."""
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _rupees(value) -> str:
    return f"Rs. {float(value or 0):,.2f}"


def _how(method) -> str:
    return "UPI" if method == "upi" else (method or "cash").title()


def _event(id_, kind, title, body, at, screen, target_id=None) -> Dict:
    return {
        "id": id_,
        "kind": kind,
        "title": title,
        "body": body,
        "created_at": _iso(at),
        "screen": screen,  # which screen the app opens when it is tapped
        "target_id": str(target_id) if target_id else None,
    }


def feed(db: Session, user: User, since: datetime, limit: int = 50) -> List[Dict]:
    """Everything this user should hear about after `since`, oldest first."""
    since = clamp_since(since)
    role = user.role
    events: List[Dict] = []

    if role in MONEY_ROLES + (UserRole.SALES,):
        for o in (
            db.query(Order)
            .filter(Order.source == "web", Order.created_at > _naive(since))
            .order_by(Order.created_at)
            .limit(limit)
            .all()
        ):
            who = o.customer_name or "a customer"
            events.append(
                _event(
                    f"order:{o.id}",
                    "order_web",
                    f"New website order {o.order_number}",
                    f"{who}, {_rupees(o.estimated_amount)}",
                    o.created_at,
                    "orders",
                    o.id,
                )
            )

    if role in MONEY_ROLES:
        payments = (
            db.query(OrderPayment, Order)
            .join(Order, Order.id == OrderPayment.order_id)
            .filter(OrderPayment.created_at > since, OrderPayment.voided_at.is_(None))
            .order_by(OrderPayment.created_at)
            .limit(limit)
            .all()
        )
        for p, o in payments:
            events.append(
                _event(
                    f"payment:{p.id}",
                    "payment",
                    f"{_rupees(p.amount)} received on {o.order_number}",
                    _how(p.method) + (f", {p.reference}" if p.reference else ""),
                    p.created_at,
                    "orders",
                    o.id,
                )
            )

        # stock that has just dropped to its warning level (one notice per product)
        seen = set()
        low = (
            db.query(InventoryMovement, Item)
            .join(Item, Item.id == InventoryMovement.item_id)
            .filter(
                InventoryMovement.created_at > _naive(since),
                InventoryMovement.quantity < 0,
                Item.is_active.is_(True),
                Item.current_stock <= Item.min_stock,
            )
            .order_by(InventoryMovement.created_at.desc())
            .limit(limit * 2)
            .all()
        )
        for m, item in low:
            if item.id in seen:
                continue
            seen.add(item.id)
            left = item.current_stock or 0
            events.append(
                _event(
                    f"lowstock:{item.id}:{m.id}",
                    "low_stock",
                    f"Low stock: {item.name}",
                    "Out of stock" if left <= 0 else f"Only {left} left",
                    m.created_at,
                    "stock",
                    item.id,
                )
            )

    if role in MONEY_ROLES or role == UserRole.ARTISAN:
        scans = (
            db.query(ScanJob)
            .filter(
                ScanJob.finished_at.isnot(None),
                ScanJob.finished_at > since,
                ScanJob.status.in_(("done", "failed")),
            )
            .order_by(ScanJob.finished_at)
            .limit(limit)
            .all()
        )
        for s in scans:
            if s.artisan_only and role == UserRole.MANAGER:
                continue  # restoration and sculpture scans are the artisans' and the owner's
            name = _scan_name(db, s)
            ok = s.status == "done"
            events.append(
                _event(
                    f"scan:{s.id}:{s.status}",
                    "scan_done" if ok else "scan_failed",
                    f"3D model ready: {name}" if ok else f"3D scan failed: {name}",
                    (
                        "Open it to see the files"
                        if ok
                        else (s.error or "See the scan for why")[:140]
                    ),
                    s.finished_at,
                    "restoration" if s.restoration_id else "stock",
                    s.restoration_id or s.item_id,
                )
            )

    events += _off_site_events(db, user, since, limit)
    events += _agreement_events(db, user, since, limit)
    events += _journal_events(db, user, since, limit)
    events += _task_events(db, user, since, limit)

    events.sort(key=lambda e: e["created_at"])
    return events[-limit:]


def _agreement_events(
    db: Session, user: User, since: datetime, limit: int
) -> List[Dict]:
    """An agreement waiting for my approval, or mine approved or sent back."""
    approver = iam.allowed(db, user, "demolition:agreement:approve")
    q = db.query(DemoAgreement).filter(DemoAgreement.updated_at > since)
    if not approver:
        q = q.filter(DemoAgreement.prepared_by == user.id)
    out: List[Dict] = []
    for a in q.order_by(DemoAgreement.updated_at.desc()).limit(limit):
        if approver:
            if a.status != "pending" or a.submitted_by == user.id:
                continue
            key, title = "pending", f"Agreement {a.number} is waiting for your approval"
        elif a.status == "approved":
            key, title = "approved", f"Agreement {a.number} was approved"
        elif a.status == "draft" and a.return_note:
            key, title = "returned", f"Agreement {a.number} was sent back"
        else:
            continue
        out.append(
            _event(
                f"agreement:{a.id}:{a.revision}:{key}",
                f"agreement_{key}",
                title,
                a.return_note if key == "returned" else a.title,
                a.updated_at,
                "demolition",
                a.building_id,
            )
        )
    return out


def _journal_events(db: Session, user: User, since: datetime, limit: int) -> List[Dict]:
    """A post waiting for my approval, and the decision on one I wrote."""
    s = _naive(since)
    out: List[Dict] = []

    def add(post, kind, key, at, title, body):
        out.append(
            _event(f"journal:{post.id}:{key}:{at.isoformat()}", kind, title, body,
                   at, "journal", post.id)
        )  # fmt: skip

    if iam.allowed(db, user, "site:journal:publish"):
        waiting = db.query(JournalPost).filter(
            JournalPost.draft_state == "submitted",
            JournalPost.submitted_at > s,
            or_(JournalPost.author_id.is_(None), JournalPost.author_id != user.id),
        )
        for p in waiting.limit(limit):
            add(p, "journal_submitted", "submitted", p.submitted_at,
                "Journal post waiting for approval", p.draft["title"])  # fmt: skip
    decided = db.query(JournalPost).filter(
        JournalPost.author_id == user.id,
        JournalPost.decided_by != user.id,
        JournalPost.decided_at > s,
    )
    for p in decided.limit(limit):
        returned = p.draft_state == "returned"
        if not returned and p.live is None:
            continue  # taken down or changed since; nothing certain to say
        title = (p.draft if returned else p.live)["title"]
        body = f"{title}: {p.review_note}" if returned else f"{title} is on the website"
        add(p, "journal_decided", "decided", p.decided_at,
            "Journal post sent back" if returned else "Journal post approved", body)  # fmt: skip
    return out


def _task_events(db: Session, user: User, since: datetime, limit: int) -> List[Dict]:
    """What other people did to work that is mine, that I gave out, or that I manage."""
    if not iam.allowed(db, user, "tasks:task:work"):
        return []
    my_people = db.query(User.id).filter(User.reports_to_id == user.id)
    mine = or_(Task.assignee_id == user.id, Task.created_by == user.id)
    moved = TaskEvent.kind == "status"
    rows = (
        db.query(TaskEvent, Task)
        .join(Task, Task.id == TaskEvent.task_id)
        .filter(
            TaskEvent.created_at > _naive(since),
            or_(TaskEvent.actor_id.is_(None), TaskEvent.actor_id != user.id),
            or_(
                and_(
                    TaskEvent.kind.in_(("created", "assigned")),
                    TaskEvent.to_user_id == user.id,
                ),
                and_(TaskEvent.kind == "comment", mine),
                and_(
                    moved,
                    TaskEvent.to_status.in_(("blocked", "review", "done")),
                    Task.created_by == user.id,
                ),
                and_(
                    moved,
                    TaskEvent.to_status.in_(("blocked", "review")),
                    Task.assignee_id.in_(my_people),
                ),
            ),
        )
        .order_by(TaskEvent.created_at.desc())
        .limit(limit)
        .all()
    )
    titles = {
        "blocked": "Task blocked",
        "review": "Task ready for review",
        "done": "Task done",
    }
    out = []
    for e, task in rows:
        if e.kind == "comment":
            kind, title, body = "task_comment", "New comment", f"{task.title}: {e.note}"
        elif e.kind == "status":
            kind, title = f"task_{e.to_status}", titles[e.to_status]
            body = f"{task.title}: {e.note}" if e.note else task.title
        else:
            kind, title, body = "task_assigned", "New task for you", task.title
        out.append(
            _event(f"task:{e.id}", kind, title, body[:200], e.created_at, "tasks",
                   task.id)
        )  # fmt: skip
    return out


def _off_site_events(
    db: Session, user: User, since: datetime, limit: int
) -> List[Dict]:
    """A person under me checked in or out away from every plant unit."""
    team = team_service.report_ids(db, user)
    if not team:
        return []
    names = {
        u.id: u.full_name or u.username
        for u in db.query(User).filter(User.id.in_(team))
    }
    out: List[Dict] = []
    s = _naive(since)
    rows = (
        db.query(Attendance)
        .filter(
            Attendance.user_id.in_(team),
            or_(
                and_(
                    Attendance.check_in > s,
                    Attendance.location_status == plant_unit_service.OFF_SITE,
                    # a manager-marked row carries the manager's position, not theirs
                    Attendance.recorded_by == Attendance.user_id,
                ),
                and_(
                    Attendance.check_out > s,
                    Attendance.check_out_location_status == plant_unit_service.OFF_SITE,
                ),
            ),
        )
        .limit(limit)
        .all()
    )
    for a in rows:
        who = names.get(a.user_id, "Someone")
        for when, at, status in (
            ("in", a.check_in, a.location_status),
            ("out", a.check_out, a.check_out_location_status),
        ):
            if at and at > s and status == plant_unit_service.OFF_SITE:
                if when == "in" and a.recorded_by != a.user_id:
                    continue
                out.append(
                    _event(
                        f"attendance:{a.id}:{when}",
                        "attendance_off_site",
                        f"{who} checked {when} away from the workshop",
                        "Their phone was outside every plant unit",
                        at,
                        "attendance",
                        a.user_id,
                    )
                )
    return out


def _scan_name(db: Session, scan: ScanJob) -> str:
    if scan.restoration_id:
        p = db.get(RestorationProject, scan.restoration_id)
        if p:
            return p.title
    if scan.item_id:
        item = db.get(Item, scan.item_id)
        if item:
            return item.name
    return "a scan"
