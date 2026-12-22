import logging
from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.ratelimit import public_rate_limit
from app.core.security import create_access_token
from app.db.deps import get_current_user, get_db
from app.iam import service as iam
from app.iam.service import Access, require, require_place
from app.models.user import User
from app.schemas.user import (
    ForgotPassword,
    PasswordChange,
    PasswordReset,
    SetPasswordWithCode,
    UserCreate,
    UserResponse,
    UserUpdate,
)
from app.services import (
    auth_service,
    device_session_service,
    login_guard,
    staff_code_service,
    two_step_service,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post("/register", response_model=UserResponse)
def register(
    user: UserCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("people:user:create")),
):
    """
    Create a new staff account.

    Leave `password` out and the person is emailed a code to set their own, so the
    owner never knows it (503 if email is not set up: the account is still created and
    "send-invite" can be used once it is).

    Needs the matching people:user:* permission (the owner, by default). The very first owner is created from the command line
    (`python -m app.cli create-owner`), since nobody can be logged in yet.

    Args:
        user (UserCreate): User registration data.
        db (Session): Database session.
        current_user (User): The authenticated owner.

    Returns:
        UserResponse: The newly created user.
    """
    iam.check_may_grant_role(
        db, current_user, user.role
    )  # no handing out more than you hold
    created = auth_service.register_user(db, user, actor_id=current_user.id)
    if user.password is None:
        staff_code_service.issue(db, created, "invite")
    return created


@router.post("/login")
def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    otp: str = Form("", max_length=20),
    db: Session = Depends(get_db),
):
    """
    Authenticate a user and return an access token.

    Someone with two-step sign-in on sends `otp` too: the code from their
    authenticator app, or a recovery code. Without it the reply is 401
    "Enter the code from your authenticator app".

    Args:
        form_data (OAuth2PasswordRequestForm): Login credentials (username, password).
        db (Session): Database session.

    Returns:
        dict: Access token and user information.

    Raises:
        HTTPException: If credentials are invalid.
    """
    ip = login_guard.client_ip(request)
    request.state.actor_name = (
        form_data.username
    )  # for the activity log, never the password
    login_guard.check(db, form_data.username, ip)  # 429 when guessing too often

    user = auth_service.find_by_username(db, form_data.username)

    # Always hash once, so an unknown username takes as long as a wrong password.
    stored = user.password_hash if user else auth_service.DUMMY_HASH
    password_ok = auth_service.verify_password(form_data.password, stored)

    if not user or not password_ok:
        logger.warning("Authentication failure for %r from %s", form_data.username, ip)
        login_guard.record_failure(db, form_data.username, ip)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    # Only someone who knows the password is told the account is switched off.
    if not user.is_active:
        raise HTTPException(
            status_code=401, detail="This account is switched off. Ask the owner."
        )
    if user.two_step:
        if not otp.strip():
            raise HTTPException(status_code=401, detail=two_step_service.CODE_NEEDED)
        if not two_step_service.check(db, user, otp):
            login_guard.record_failure(db, form_data.username, ip)  # no guessing
            raise HTTPException(status_code=401, detail=two_step_service.CODE_WRONG)
    login_guard.clear(db, form_data.username, ip)
    request.state.actor_id, request.state.actor_name = user.id, user.username

    return {
        "access_token": _access_token(user),
        "refresh_token": device_session_service.start(db, user),
        "token_type": "bearer",
        "username": user.username,
        "role": user.role,
    }


def _access_token(user: User) -> str:
    # the user's UUID, not the name, says who it is
    return create_access_token(
        {"sub": str(user.id), "username": user.username, "tv": user.token_version or 0}
    )


class RefreshToken(BaseModel):
    refresh_token: str = Field(max_length=200)


@router.post(
    "/refresh", dependencies=[Depends(public_rate_limit("auth-refresh", per_minute=60))]
)
def refresh(body: RefreshToken, request: Request, db: Session = Depends(get_db)):
    """
    A new access token for a device that is already signed in. The refresh token
    changes too: keep the one returned.
    """
    user, refresh_token = device_session_service.renew(db, body.refresh_token)
    request.state.actor_id, request.state.actor_name = user.id, user.username
    return {
        "access_token": _access_token(user),
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }


@router.post("/logout")
def logout(body: RefreshToken, db: Session = Depends(get_db)):
    """Sign this device out: its refresh token stops working."""
    device_session_service.end(db, body.refresh_token)
    return {"message": "Signed out"}


@router.get("/sessions")
def list_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List active signed-in device sessions for the current user."""
    return device_session_service.list_for_user(db, current_user)


@router.delete("/sessions/{session_id}")
def revoke_session(
    session_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Revoke one of the current user's signed-in device sessions."""
    if not device_session_service.revoke_one(db, current_user, session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"message": "Session revoked"}


@router.post("/logout-all")
def logout_all(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Sign out every device and invalidate all active access & refresh tokens."""
    revoked = device_session_service.revoke_all(db, current_user)
    return {"message": "Signed out everywhere", "revoked_sessions": revoked}


@router.post("/users/{user_id}/logout-all")
def revoke_user_sessions(
    user_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("people:user:update")),
):
    """Owner/manager: sign a staff member out of every device immediately."""
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    revoked = device_session_service.revoke_all(db, target)
    return {"message": "User signed out everywhere", "revoked_sessions": revoked}


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    """
    Get the profile of the currently authenticated user.

    Args:
        current_user (User): The authenticated user.

    Returns:
        User: The current user object.
    """
    return current_user


@router.get("/", response_model=List[UserResponse])
def list_users(
    db: Session = Depends(get_db),
    acc: Access = Depends(require_place("people:user:read")),
):
    """
    List all users in the system.

    RBAC: Restricted to OWNER, MANAGER, and SALES roles.

    Args:
        db (Session): Database session.
        current_user (User): Authenticated user performing the request.

    Returns:
        List[UserResponse]: A list of all registered users.
    """
    current_user = acc.user
    users = auth_service.list_users(
        db, scope=lambda q: acc.narrow(q, User.plant_unit_id)
    )
    if iam.allowed(db, current_user, "people:user:read_pay"):
        return users
    # people without people:user:read_pay (sales, say) pick people for attendance but do not see pay
    out = [UserResponse.model_validate(u) for u in users]
    for u in out:
        u.base_daily_wage = u.overtime_rate_per_hour = None
        u.pay_type = u.pay_amount = u.pay_upi = None
        u.id_proof_type = u.id_proof_last4 = None
    return out


@router.patch("/users/{user_id}", response_model=UserResponse)
def update_user(
    user_id: UUID,
    data: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("people:user:update")),
):
    """
    Edit a staff account: name, phone, email, role, daily wage, or switch it
    on/off. There is no delete: a switched-off account keeps its history but
    can no longer log in. Needs the matching people:user:* permission (the owner, by default).
    """
    return auth_service.update_user(db, current_user, user_id, data)


@router.post("/users/{user_id}/reset-password")
def reset_password(
    user_id: UUID,
    body: PasswordReset,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("people:user:reset_password")),
):
    """Set a new password for someone who forgot theirs. Needs the matching people:user:* permission (the owner, by default)."""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    iam.check_may_grant_role(db, current_user, user.role, strict=False)
    auth_service.set_password(
        db, user, body.new_password, actor_id=current_user.id, action="PASSWORD_RESET"
    )
    return {"message": "Password changed"}


@router.post("/me/password")
def change_my_password(
    body: PasswordChange,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change your own password (needs the current one)."""
    user = db.get(User, current_user.id)  # in this request's own session
    if not auth_service.verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is wrong")
    auth_service.set_password(db, user, body.new_password, actor_id=user.id)
    # every session just ended; hand this device fresh ones so it stays signed in
    return {
        "message": "Password changed",
        "access_token": _access_token(user),
        "refresh_token": device_session_service.start(db, user),
        "token_type": "bearer",
    }


class Password(BaseModel):
    password: str = Field(max_length=200)


class Code(BaseModel):
    code: str = Field(max_length=20)


def _me_with_password(db: Session, current_user: User, password: str) -> User:
    user = db.get(User, current_user.id)  # in this request's own session
    if not auth_service.verify_password(password, user.password_hash):
        raise HTTPException(status_code=400, detail="Password is wrong")
    return user


@router.post("/me/two-step/setup")
def two_step_setup(
    body: Password,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Step 1: a key for the authenticator app, as text, as an otpauth:// link and as a QR
    code (rows of 0 and 1). Then call enable with the code the app shows.
    """
    user = _me_with_password(db, current_user, body.password)
    if user.two_step:
        raise HTTPException(status_code=409, detail="Two-step sign-in is already on")
    return two_step_service.start(db, user)


@router.post(
    "/me/two-step/enable",
    dependencies=[Depends(public_rate_limit("two-step-enable"))],
)
def two_step_enable(
    body: Code,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Step 2: switches it on and returns the recovery codes. They are shown only now."""
    user = db.get(User, current_user.id)
    if user.two_step:
        raise HTTPException(status_code=409, detail="Two-step sign-in is already on")
    codes = two_step_service.enable(db, user, body.code)
    if codes is None:
        raise HTTPException(status_code=400, detail=two_step_service.CODE_WRONG)
    return {"recovery_codes": codes}


@router.post("/me/two-step/disable")
def two_step_disable(
    body: Password,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Switch your own two-step sign-in off (needs your password)."""
    user = _me_with_password(db, current_user, body.password)
    two_step_service.disable(db, user, user.id)
    return {"message": "Two-step sign-in is off"}


@router.post("/users/{user_id}/two-step/off")
def two_step_off_for(
    user_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("people:user:reset_password")),
):
    """For someone who lost their phone. Signs them out everywhere. Needs the same
    permission as resetting their password (the owner, by default)."""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    iam.check_may_grant_role(db, current_user, user.role, strict=False)
    user.token_version = (user.token_version or 0) + 1
    two_step_service.disable(db, user, current_user.id)
    return {"message": "Two-step sign-in is off for them"}


@router.post(
    "/password/forgot",
    dependencies=[Depends(public_rate_limit("password-forgot"))],
)
def forgot_password(body: ForgotPassword, db: Session = Depends(get_db)):
    """Email a reset code. The reply is the same whether or not the address has an account."""
    staff_code_service.forgot(db, body.email)
    return {"message": "If that email belongs to an account, a code is on its way."}


@router.post(
    "/password/set",
    dependencies=[Depends(public_rate_limit("password-set"))],
)
def set_password_with_code(body: SetPasswordWithCode, db: Session = Depends(get_db)):
    """Choose a new password with the emailed code (an invite or a reset)."""
    staff_code_service.set_password_with_code(
        db, body.email, body.code, body.new_password
    )
    return {"message": "Password set. You can sign in now."}


@router.post("/users/{user_id}/send-invite")
def send_invite(
    user_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require("people:user:invite")),
):
    """Email this person a fresh code to set their password (a lost or expired invite). OWNER only."""
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=404, detail="User not found")
    iam.check_may_grant_role(db, current_user, user.role, strict=False)
    staff_code_service.issue(db, user, "invite")
    return {"message": f"A code was sent to {user.email}"}
