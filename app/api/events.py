"""
GET /events: server-sent events telling a signed-in client which lists changed.
See docs/LIVE_EVENTS.md.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.core.security import oauth2_scheme
from app.db.deps import get_current_user
from app.db.session import SessionLocal
from app.repositories.sqlalchemy_repo import SQLAlchemyUnitOfWork
from app.services import live_service

router = APIRouter(tags=["Live changes"])


@router.get("/events")
async def events(request: Request, token: str = Depends(oauth2_scheme)):
    def check():
        # its own short session: a dependency's would stay open as long as the stream
        with SessionLocal() as db:
            user = get_current_user(request, token, SQLAlchemyUnitOfWork(db))
            return user.id, live_service.allowed_topics(db, user)

    user_id, topics = await run_in_threadpool(check)
    if live_service.hub.listening(user_id) >= live_service.MAX_STREAMS_PER_USER:
        raise HTTPException(status_code=429, detail="Too many live connections")
    return StreamingResponse(
        live_service.stream(user_id, topics, lambda: check()[1]),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )
