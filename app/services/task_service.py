"""
The task board.

Teams are the reporting chart (see team_service): a person sees their own tasks, the ones
they made, and those of everyone under them; the owner sees all. Work is given down the
chart or to yourself. Whoever can see a task may move it between columns; changing the
rest (and cancelling) is for whoever made it and the managers above whoever has it.

Production jobs appear as read-only cards worked out from the jobs themselves, so nobody
records the same work twice.

# ponytail: the board and summary read every open task into memory; page them if a
# column ever holds hundreds of cards.
"""

from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional, Set
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

from app.iam import service as iam
from app.models.enums import UserRole
from app.models.production_job import ProductionJob
from app.models.site_content import _now
from app.models.task import Task, TaskEvent
from app.models.user import User
from app.schemas.task import TaskChange, TaskCreate
from app.services import team_service
from app.services.profit_service import india_today

ACTION = "tasks:task:work"
COLUMNS = ("todo", "in_progress", "blocked", "review", "done")
JOB_COLUMN = {"pending": "todo", "in_progress": "in_progress", "completed": "done"}
PRIORITY_RANK = {"urgent": 0, "high": 1, "normal": 2, "low": 3}


def _name(user: User) -> str:
    return user.full_name or user.username


def _names(db: Session, ids) -> Dict[UUID, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: _name(u) for u in db.query(User).filter(User.id.in_(ids))}


class Reach:
    """Whose work one person may see and hand out."""

    def __init__(self, db: Session, user: User):
        self.me = user.id
        self.owner = user.role == UserRole.OWNER
        self.team: Set[UUID] = team_service.report_ids(db, user)
        self.mine = self.team | {user.id}

    def sees(self, task: Task) -> bool:
        if self.owner or task.created_by == self.me:
            return True
        return (task.assignee_id or task.created_by) in self.mine

    def edits(self, task: Task) -> bool:
        if self.owner or task.created_by == self.me:
            return True
        return (task.assignee_id or task.created_by) in self.team

    def narrow(self, query):
        if self.owner:
            return query
        return query.filter(
            or_(
                Task.created_by == self.me,
                Task.assignee_id.in_(self.mine),
                Task.assignee_id.is_(None) & Task.created_by.in_(self.mine),
            )
        )


def _check_assignee(db: Session, reach: Reach, assignee_id: Optional[UUID]) -> None:
    if assignee_id is None:
        return
    if not reach.owner and assignee_id not in reach.mine:
        raise HTTPException(
            status_code=403,
            detail="You can give work to yourself or to people under you",
        )
    person = db.get(User, assignee_id)
    if not person or not person.is_active or not iam.allowed(db, person, ACTION):
        raise HTTPException(
            status_code=400, detail="Choose an active person who uses the board"
        )


def _overdue(due: Optional[date], status: str) -> bool:
    return bool(due and status not in ("done", "cancelled") and due < india_today())


def _number(task: Task) -> str:
    return f"T-{task.number:04d}"


def _out(db: Session, reach: Reach, task: Task) -> dict:
    return {
        "id": task.id,
        "number": _number(task),
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "priority": task.priority,
        "assignee_id": task.assignee_id,
        "assignee_name": _names(db, [task.assignee_id]).get(task.assignee_id),
        "created_by": task.created_by,
        "due_date": task.due_date,
        "overdue": _overdue(task.due_date, task.status),
        "blocked_reason": task.blocked_reason,
        "completed_at": task.completed_at,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "can_edit": reach.edits(task),
    }


def _find(db: Session, reach: Reach, task_id: UUID, lock: bool = False) -> Task:
    query = db.query(Task).filter(Task.id == task_id)
    if lock:  # two people moving one card must each leave a true line of history
        query = query.with_for_update().populate_existing()
    task = query.first()
    if not task or not reach.sees(task):
        raise HTTPException(status_code=404, detail="Task not found")
    return task


def _log(db: Session, task: Task, user: User, kind: str, **fields) -> TaskEvent:
    row = TaskEvent(task_id=task.id, actor_id=user.id, kind=kind, **fields)
    db.add(row)
    return row


def create(db: Session, user: User, data: TaskCreate) -> dict:
    reach = Reach(db, user)
    fields = data.model_dump()
    if "assignee_id" not in data.model_fields_set:
        fields["assignee_id"] = user.id
    _check_assignee(db, reach, fields["assignee_id"])
    task = Task(created_by=user.id, **fields)
    db.add(task)
    db.flush()
    _log(db, task, user, "created", to_user_id=task.assignee_id, to_status="todo")
    db.commit()
    return _out(db, reach, task)


def change(db: Session, user: User, task_id: UUID, data: TaskChange) -> dict:
    reach = Reach(db, user)
    task = _find(db, reach, task_id, lock=True)
    sent = data.model_dump(exclude_unset=True)
    status = sent.get("status", task.status)
    reason = None
    if status == "blocked":
        reason = sent.get("blocked_reason", task.blocked_reason)
        if not reason:
            raise HTTPException(status_code=400, detail="Say what is blocking it")
    sent["blocked_reason"] = reason
    changed = {k: v for k, v in sent.items() if getattr(task, k) != v}
    if not changed:
        return _out(db, reach, task)

    moving_only = set(changed) <= {"status", "blocked_reason"}
    cancelling = "status" in changed and "cancelled" in (task.status, status)
    if (cancelling or not moving_only) and not reach.edits(task):
        raise HTTPException(
            status_code=403,
            detail="Only whoever gave this task, or a manager above, can change that",
        )
    if "assignee_id" in changed:
        _check_assignee(db, reach, changed["assignee_id"])
        _log(db, task, user, "assigned", to_user_id=changed["assignee_id"])
    if "status" in changed:
        _log(db, task, user, "status", from_status=task.status, to_status=status,
             note=reason)  # fmt: skip
        task.completed_at = _now() if status == "done" else None
    edited = set(changed) - {"assignee_id", "status"}
    if "status" in changed:
        edited.discard("blocked_reason")  # told on the status line
    if edited:
        _log(db, task, user, "edited", note=", ".join(sorted(edited)))
    for key, value in changed.items():
        setattr(task, key, value)
    db.commit()
    return _out(db, reach, task)


def comment(db: Session, user: User, task_id: UUID, note: str) -> TaskEvent:
    task = _find(db, Reach(db, user), task_id)
    row = _log(db, task, user, "comment", note=note)
    db.commit()
    db.refresh(row)
    row.actor_name = _name(user)
    return row


def detail(db: Session, user: User, task_id: UUID) -> dict:
    reach = Reach(db, user)
    task = _find(db, reach, task_id)
    history = (
        db.query(TaskEvent)
        .filter(TaskEvent.task_id == task.id)
        .order_by(TaskEvent.created_at)
        .all()
    )
    names = _names(db, [e.actor_id for e in history])
    for e in history:
        e.actor_name = names.get(e.actor_id)
    return {**_out(db, reach, task), "history": history}


# ------------------------------------------------------------------ the board


def _task_cards(db: Session, reach: Reach, done_since) -> List[dict]:
    query = db.query(Task).filter(
        Task.status.in_(COLUMNS),
        or_(Task.status != "done", Task.completed_at >= done_since),
    )
    return [
        {
            "id": t.id,
            "kind": "task",
            "number": _number(t),
            "title": t.title,
            "status": t.status,
            "priority": t.priority,
            "person_ids": {t.assignee_id} if t.assignee_id else set(),
            "due_date": t.due_date,
            "blocked_reason": t.blocked_reason,
            "made_at": t.created_at,
            "done_at": t.completed_at,
        }
        for t in reach.narrow(query)
    ]


def _job_cards(db: Session, reach: Reach, done_since) -> List[dict]:
    query = (
        db.query(ProductionJob)
        .options(
            selectinload(ProductionJob.worker_assignments),
            selectinload(ProductionJob.item),
        )
        .filter(
            ProductionJob.status.in_(JOB_COLUMN),
            or_(
                ProductionJob.status != "completed",
                ProductionJob.completed_at >= done_since,
            ),
        )
    )
    cards = []
    for j in query:
        people = {a.worker_id for a in j.worker_assignments if a.removed_at is None}
        if j.assigned_to:
            people.add(j.assigned_to)
        if not (reach.owner or people & reach.mine):
            continue
        cards.append(
            {
                "id": j.id,
                "kind": "job",
                "number": j.job_number,
                "title": j.custom_desc or (j.item.name if j.item else "Production job"),
                "status": JOB_COLUMN[j.status],
                "priority": "normal",
                "person_ids": people,
                "due_date": j.expected_by,
                "blocked_reason": None,
                "made_at": j.created_at,
                "done_at": j.completed_at,
            }
        )
    return cards


def _cards(db: Session, reach: Reach, done_since) -> List[dict]:
    """Every card I may see, tasks and workshop jobs."""
    cards = _task_cards(db, reach, done_since) + _job_cards(db, reach, done_since)
    for c in cards:
        c["overdue"] = _overdue(c["due_date"], c["status"])
    return cards


def _urgency(card: dict):
    return (
        PRIORITY_RANK[card["priority"]],
        card["due_date"] or date.max,
        card["made_at"],
    )


def board(
    db: Session,
    user: User,
    person: Optional[UUID] = None,
    team: Optional[UUID] = None,
    done_days: int = 14,
) -> dict:
    reach = Reach(db, user)
    for chosen in (person, team):
        if chosen and not reach.owner and chosen not in reach.mine:
            raise HTTPException(status_code=403, detail="They are not under you")
    cards = _cards(db, reach, _now() - timedelta(days=done_days))
    if person:
        cards = [c for c in cards if person in c["person_ids"]]
    if team:
        lead = db.get(User, team)
        members = {team} | (team_service.report_ids(db, lead) if lead else set())
        cards = [c for c in cards if c["person_ids"] & members]

    names = _names(db, [i for c in cards for i in c["person_ids"]])
    columns = defaultdict(list)
    for c in cards:
        c["people"] = sorted(
            ({"id": i, "name": names.get(i, "?")} for i in c["person_ids"]),
            key=lambda p: p["name"].lower(),
        )
        columns[c["status"]].append(c)
    for status, rows in columns.items():
        if status == "done":  # newest finished first
            rows.sort(key=lambda c: c["done_at"], reverse=True)
        else:
            rows.sort(key=_urgency)
    return {"columns": [{"status": s, "cards": columns[s]} for s in COLUMNS]}


def summary(db: Session, user: User) -> List[dict]:
    """How the work of each person under me stands."""
    reach = Reach(db, user)
    if not reach.team:
        return []
    rows = {
        u.id: {
            "user_id": u.id,
            "name": _name(u),
            "role": u.role,
            "reports_to_id": u.reports_to_id,
            **dict.fromkeys(COLUMNS[:-1], 0),
            "overdue": 0,
            "done_last_7_days": 0,
        }
        for u in db.query(User).filter(User.id.in_(reach.team))
        if iam.allowed(db, u, ACTION)
    }
    for card in _cards(db, reach, _now() - timedelta(days=7)):
        for uid in card["person_ids"] & rows.keys():
            row = rows[uid]
            if card["status"] == "done":
                row["done_last_7_days"] += 1
            else:
                row[card["status"]] += 1
                row["overdue"] += card["overdue"]
    return sorted(rows.values(), key=lambda r: r["name"].lower())
