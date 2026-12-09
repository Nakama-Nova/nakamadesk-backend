"""The Google Drive backup, for the owner: when it last ran, and "Back up now"."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.deps import get_db
from app.iam.service import require
from app.models.user import User
from app.services import backup_service

router = APIRouter(prefix="/backup", tags=["Backup"])


@router.get("/status")
def read_status(
    _: User = Depends(require("system:backup:read")), db: Session = Depends(get_db)
):
    return backup_service.status(db)


@router.post("/request")
def back_up_now(
    user: User = Depends(require("system:backup:run")), db: Session = Depends(get_db)
):
    """The server picks the request up within a few minutes."""
    return backup_service.request(db, user.username)
