import logging
import threading
import time
from collections import defaultdict, deque
from typing import List, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.assistant import service
from app.assistant import tools as T
from app.assistant.llm import LLMError, configured_llm
from app.core.config import settings
from app.db.deps import get_current_user, get_db
from app.models.user import User

router = APIRouter(prefix="/assistant", tags=["Assistant"])
log = logging.getLogger(__name__)

_hits = defaultdict(deque)
_lock = threading.Lock()


def _limit(user_id) -> None:
    """At most ASSISTANT_RATE_LIMIT questions a minute per person (each can cost several
    model calls). ponytail: in memory and per process, like app/core/ratelimit.py."""
    now = time.monotonic()
    with _lock:
        q = _hits[user_id]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= settings.ASSISTANT_RATE_LIMIT:
            raise HTTPException(
                status_code=429, detail="Too many questions. Wait a minute."
            )
        q.append(now)


def get_llm():
    """A dependency so tests can swap the model for a scripted one."""
    return configured_llm()


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: List[Turn] = Field(default_factory=list, max_length=40)


def _role(user: User) -> str:
    return getattr(user.role, "value", user.role)


@router.get("/capabilities")
def capabilities(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """What this person can ask the assistant, with a sample question for each.

    Any signed-in staff member. The list is cut to their role, so a worker is never
    shown payroll questions and a sales person never sees profit ones.
    """
    return {
        "enabled": bool(settings.ANTHROPIC_API_KEY),
        "role": _role(current_user),
        "can_ask": T.describe(T.offered(db, current_user)),
    }


@router.post("/chat")
async def chat(
    body: ChatRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    llm=Depends(get_llm),
):
    """Ask a question in plain words; get an answer built from live data.

    The assistant looks things up as YOU: it sends your own login to the same routes the
    apps use, so you only ever get what your role could open yourself. It cannot change
    anything. Send the earlier turns back in `history` (the server keeps none).
    """
    if llm is None:
        raise HTTPException(status_code=503, detail="The assistant is not set up yet")
    _limit(current_user.id)

    def prepare():
        role, tools = _role(current_user), T.offered(db, current_user)
        db.rollback()  # end the read transaction: the model call below can take seconds
        return role, tools

    role, tools = await run_in_threadpool(prepare)
    try:
        return await service.chat(
            request.app,
            llm,
            role,
            tools,
            body.message,
            [t.model_dump() for t in body.history],
            request.headers.get("authorization"),
        )
    except LLMError as e:
        log.warning("assistant model error: %s", e)
        raise HTTPException(
            status_code=502, detail="The assistant is unavailable right now"
        ) from None
