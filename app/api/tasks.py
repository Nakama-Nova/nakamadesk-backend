"""
The task board (see docs/TASKS.md). Who sees and changes what follows the reporting chart.
"""

from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.db.deps import get_db
from app.iam.service import require
from app.models.user import User
from app.schemas.task import (
    Board,
    CommentIn,
    EventOut,
    PersonLoad,
    TaskChange,
    TaskCreate,
    TaskDetail,
    TaskOut,
)
from app.services import task_service

router = APIRouter(prefix="/tasks", tags=["Tasks"])

member = require(task_service.ACTION)


@router.post("", response_model=TaskOut, status_code=201)
def create_task(body: TaskCreate, user: User = Depends(member), db=Depends(get_db)):
    """A new card: for me, for someone under me, or (assignee null) for the backlog."""
    return task_service.create(db, user, body)


@router.get("/board", response_model=Board)
def board(
    person: Optional[UUID] = None,
    team: Optional[UUID] = Query(None, description="this person and all under them"),
    done_days: int = Query(14, ge=1, le=90),
    user: User = Depends(member),
    db=Depends(get_db),
):
    """The columns, with every task and workshop job I may see."""
    return task_service.board(db, user, person, team, done_days)


@router.get("/summary", response_model=List[PersonLoad])
def summary(user: User = Depends(member), db=Depends(get_db)):
    """Counts for each person under me. Empty when nobody reports to me."""
    return task_service.summary(db, user)


@router.get("/{task_id}", response_model=TaskDetail)
def get_task(task_id: UUID, user: User = Depends(member), db=Depends(get_db)):
    return task_service.detail(db, user, task_id)


@router.patch("/{task_id}", response_model=TaskOut)
def change_task(
    task_id: UUID,
    body: TaskChange,
    user: User = Depends(member),
    db=Depends(get_db),
):
    """Move the card, reassign it or edit it."""
    return task_service.change(db, user, task_id, body)


@router.post("/{task_id}/comments", response_model=EventOut, status_code=201)
def add_comment(
    task_id: UUID,
    body: CommentIn,
    user: User = Depends(member),
    db=Depends(get_db),
):
    return task_service.comment(db, user, task_id, body.note)
