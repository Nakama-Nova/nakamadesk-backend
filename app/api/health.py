import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.deps import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("/")
def health_check(db: Session = Depends(get_db)):
    """
    Is the API up AND can it reach its database? Docker, releases and the uptime
    monitor ask this. 503 when the database does not answer.
    """
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Health check: the database does not answer")
        raise HTTPException(status_code=503, detail="Database unavailable") from None
    return {"status": "ok"}
