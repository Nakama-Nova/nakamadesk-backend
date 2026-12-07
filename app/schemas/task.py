"""Task board requests and answers."""

from datetime import date, datetime
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)
from typing_extensions import Annotated

Status = Literal["todo", "in_progress", "blocked", "review", "done", "cancelled"]
Priority = Literal["low", "normal", "high", "urgent"]
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
Note = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class TaskCreate(BaseModel):
    title: Title
    description: Optional[str] = Field(None, max_length=5000)
    # left out = mine; null = backlog, nobody yet
    assignee_id: Optional[UUID] = None
    priority: Priority = "normal"
    due_date: Optional[date] = None


class TaskChange(BaseModel):
    """Send only what changes."""

    title: Optional[Title] = None
    description: Optional[str] = Field(None, max_length=5000)
    assignee_id: Optional[UUID] = None
    priority: Optional[Priority] = None
    due_date: Optional[date] = None
    status: Optional[Status] = None
    blocked_reason: Optional[Reason] = None

    @field_validator("title", "priority", "status", mode="before")
    @classmethod
    def not_emptied(cls, value):
        if value is None:
            raise ValueError("cannot be empty")
        return value


class CommentIn(BaseModel):
    note: Note


class EventOut(BaseModel):
    id: UUID
    actor_id: Optional[UUID] = None
    actor_name: Optional[str] = None
    kind: str
    to_user_id: Optional[UUID] = None
    from_status: Optional[str] = None
    to_status: Optional[str] = None
    note: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TaskOut(BaseModel):
    id: UUID
    number: str
    title: str
    description: Optional[str] = None
    status: str
    priority: str
    assignee_id: Optional[UUID] = None
    assignee_name: Optional[str] = None
    created_by: Optional[UUID] = None
    due_date: Optional[date] = None
    overdue: bool
    blocked_reason: Optional[str] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    can_edit: bool = Field(description="may I change more than the column?")


class TaskDetail(TaskOut):
    history: List[EventOut]


class PersonRef(BaseModel):
    id: UUID
    name: str


class Card(BaseModel):
    """One card. A `job` card mirrors a production job: change it in Production."""

    id: UUID
    kind: Literal["task", "job"]
    number: str
    title: str
    status: str
    priority: str
    people: List[PersonRef]
    due_date: Optional[date] = None
    overdue: bool
    blocked_reason: Optional[str] = None


class BoardColumn(BaseModel):
    status: str
    cards: List[Card]


class Board(BaseModel):
    columns: List[BoardColumn]


class PersonLoad(BaseModel):
    user_id: UUID
    name: str
    role: str
    reports_to_id: Optional[UUID] = None
    todo: int = 0
    in_progress: int = 0
    blocked: int = 0
    review: int = 0
    overdue: int = 0
    done_last_7_days: int = 0
