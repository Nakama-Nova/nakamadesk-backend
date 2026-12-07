"""The task board: pieces of work given to staff, and what happened to each."""

import uuid

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Sequence,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.base import Base
from app.models.site_content import _now

task_number_seq = Sequence("task_number_seq", metadata=Base.metadata)


def _id():
    return Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def _user(**kw):
    return Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        **kw,
    )


class Task(Base):
    """One card on the board. `status` is its column; cancelled cards are not shown."""

    __tablename__ = "tasks"

    id = _id()
    # shown as T-0001
    number = Column(
        Integer,
        task_number_seq,
        server_default=task_number_seq.next_value(),
        nullable=False,
        unique=True,
    )
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="todo")
    priority = Column(String(10), nullable=False, default="normal")
    assignee_id = _user(index=True)  # empty = in the backlog
    created_by = _user(index=True)
    due_date = Column(Date, nullable=True)
    blocked_reason = Column(String(500), nullable=True)  # only while blocked
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_now)
    updated_at = Column(DateTime, nullable=False, default=_now, onupdate=_now)


class TaskEvent(Base):
    """A task's history: created, assigned, status, edited or comment. Never changed."""

    __tablename__ = "task_events"

    id = _id()
    task_id = Column(
        UUID(as_uuid=True),
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    actor_id = _user()
    kind = Column(String(10), nullable=False)
    to_user_id = _user()  # who it was given to (created, assigned)
    from_status = Column(String(20), nullable=True)
    to_status = Column(String(20), nullable=True)
    note = Column(String(2000), nullable=True)
    created_at = Column(DateTime, nullable=False, default=_now, index=True)
