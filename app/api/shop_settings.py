"""The settings forms of the staff apps (app/services/shop_settings.py)."""

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.db.deps import get_current_user, get_db
from app.iam import service as iam
from app.models.user import User
from app.services import shop_settings

router = APIRouter(prefix="/settings", tags=["Settings"])


def _view(db: Session, user: User, group: str) -> dict:
    return {
        "values": shop_settings.values(db, group),
        "saved": shop_settings.saved(db, group),
        "can_edit": iam.allowed(db, user, shop_settings.GROUPS[group].action),
    }


@router.get("")
def read(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Every group this person may see, with what is in force and what was filled in."""
    out = {}
    for group, kind in shop_settings.GROUPS.items():
        view = _view(db, user, group)
        if kind.everyone_reads or view["can_edit"]:
            out[group] = view
    return out


@router.put("/{group}")
def save(
    group: str,
    body: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Send only what changes; null puts a value back to the built-in one."""
    kind = shop_settings.GROUPS.get(group)
    if not kind:
        raise HTTPException(404, "No such settings")
    if not iam.allowed(db, user, kind.action):
        raise HTTPException(
            403, f"Operation not permitted. Missing permission: {kind.action}"
        )
    try:
        checked = kind.model.model_validate(body)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise HTTPException(422, f"{where}: {first['msg']}") from None
    shop_settings.save(db, user, group, checked)
    db.commit()
    return _view(db, user, group)
