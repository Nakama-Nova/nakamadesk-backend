from typing import List, Optional, Set

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.deps import get_current_user, get_db
from app.iam import defaults, evaluator
from app.iam.actions import ACTIONS
from app.models.iam import IamPolicy, IamRole, IamRolePolicy, IamUserRole
from app.models.plant_unit import PlantUnit
from app.models.user import User


def _key(role) -> str:
    return getattr(role, "value", role)


def role_statements(db: Session, role: IamRole) -> List[dict]:
    rows = (
        db.query(IamPolicy)
        .join(IamRolePolicy, IamRolePolicy.policy_id == IamPolicy.id)
        .filter(IamRolePolicy.role_id == role.id)
        .all()
    )
    return [s for p in rows for s in p.document["statements"]]


def statements_for(db: Session, user: User) -> List[evaluator.Scoped]:
    """Everything this person's roles say: their main role plus any extra assignments."""
    out: List[evaluator.Scoped] = []
    main = _key(user.role)
    role = db.query(IamRole).filter(IamRole.key == main).first()
    if role:
        out += [(s, None) for s in role_statements(db, role)]
    elif main in defaults.SYSTEM_ROLES:  # seed row missing: use the built-in
        out += [(s, None) for s in defaults.SYSTEM_ROLES[main][1]]
    extras = (
        db.query(IamUserRole, IamRole)
        .join(IamRole, IamRole.id == IamUserRole.role_id)
        .filter(IamUserRole.user_id == user.id)
        .all()
    )
    for ur, r in extras:
        scope = str(ur.plant_unit_id) if ur.plant_unit_id else None
        out += [(s, scope) for s in role_statements(db, r)]
    return out


def allowed(
    db: Session,
    user: User,
    action: str,
    resource: str = "*",
    ctx: Optional[dict] = None,
) -> bool:
    ctx = {"user_id": user.id, **(ctx or {})}
    return evaluator.decide(statements_for(db, user), action, resource, ctx)


def require(action: str):
    """Route guard, the replacement for check_role([...])."""
    if action not in ACTIONS:
        raise RuntimeError(
            f"unregistered action: {action}"
        )  # fails at import, not in prod

    def dep(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
        if not allowed(db, user, action):
            raise HTTPException(
                status_code=403,
                detail=f"Operation not permitted. Missing permission: {action}",
            )
        return user

    return dep


class Access:
    """What one caller may do with one action, and where (see docs/IAM_DESIGN.md s.8).

    A global role covers every place; a place-limited extra role covers only its place.
    The route says which place a request is about with check(); a list narrows itself
    with narrow().
    """

    def __init__(self, db: Session, user: User, action: str):
        self.db, self.user, self.action = db, user, action
        self.stmts = statements_for(db, user)
        self._ctx = {"user_id": user.id}
        self.everywhere = evaluator.decide(self.stmts, action, "*", self._ctx)
        self._scoped = {sc for _, sc in self.stmts if sc}
        self._places: Optional[Set[str]] = None

    def covers(self, place) -> bool:
        """May the caller do this in `place`? A request about no place (None) is global-only."""
        if place is None:
            return self.everywhere
        ctx = {**self._ctx, "plant_unit_id": str(place)}
        return evaluator.decide(self.stmts, self.action, "*", ctx)

    def check(self, place) -> None:
        if not self.covers(place):
            raise HTTPException(
                status_code=403,
                detail=f"Operation not permitted here. Missing permission: {self.action}",
            )

    def places(self) -> Set[str]:
        """Ids of every place the caller may do this in (all of them for a global holder)."""
        if self._places is None:
            ids = (str(i) for (i,) in self.db.query(PlantUnit.id).all())
            self._places = {i for i in ids if self.covers(i)}
        return self._places

    @property
    def limited(self) -> bool:
        """True when lists must be filtered (a place-limited holder, or any place-limited role)."""
        return not (self.everywhere and not self._scoped)

    def narrow(self, query, column):
        """Keep only rows in the caller's places. Rows with no place need a global right.
        A pure global holder is not filtered at all (same SQL as before)."""
        if not self.limited:
            return query
        return query.filter(self.cond(column))

    def cond(self, column):
        c = column.in_(list(self.places()))
        return (c | column.is_(None)) if self.everywhere else c


def require_place(action: str):
    """Like require(), but also lets people who hold `action` only for some places in.

    The route MUST then call .check(place) for the place the request is about, or
    .narrow(query, column) on a list; without that it would be open to every place.
    Plain require() stays global-only, so a route not converted yet is closed to
    place managers rather than open.
    """
    if action not in ACTIONS:
        raise RuntimeError(f"unregistered action: {action}")

    def dep(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
        acc = Access(db, user, action)
        if not (acc.everywhere or acc.places()):
            raise HTTPException(
                status_code=403,
                detail=f"Operation not permitted. Missing permission: {action}",
            )
        return acc

    return dep


def my_permissions(db: Session, user: User) -> dict:
    stmts = statements_for(db, user)
    scopes = {sc for _, sc in stmts if sc}
    ctx = {"user_id": user.id}
    return {
        "role": _key(user.role),
        "allowed": [a for a in ACTIONS if evaluator.decide(stmts, a, "*", ctx)],
        "by_plant_unit": {
            sc: [
                a
                for a in ACTIONS
                if evaluator.decide(stmts, a, "*", {**ctx, "plant_unit_id": sc})
            ]
            for sc in scopes
        },
    }


def ensure_system_roles(db: Session) -> None:
    """Create any missing built-in role (the migration does this in production)."""
    for key, (label, statements) in defaults.SYSTEM_ROLES.items():
        if db.query(IamRole).filter(IamRole.key == key).first():
            continue
        role = IamRole(key=key, label=label, is_system=True)
        pol = IamPolicy(
            name=f"{key}-default",
            document=defaults.document(statements),
            is_system=True,
        )
        db.add_all([role, pol])
        db.flush()
        db.add(IamRolePolicy(role_id=role.id, policy_id=pol.id))
    db.commit()


def check_may_grant_role(
    db: Session, actor: User, role_key, strict: bool = True
) -> None:
    """403 unless the actor holds every permission the role carries.

    Stops anyone handing out, or editing someone who holds, more than they have. An
    unknown role is a 422 when strict (naming a role) and ignored when not (looking at
    someone's old role)."""
    role_key = _key(role_key)
    role = db.query(IamRole).filter(IamRole.key == role_key).first()
    if role:
        stmts = role_statements(db, role)
    elif role_key in defaults.SYSTEM_ROLES:
        stmts = defaults.SYSTEM_ROLES[role_key][1]
    elif strict:
        raise HTTPException(status_code=422, detail=f"No such role: {role_key}")
    else:
        return
    over = evaluator.can_grant(statements_for(db, actor), defaults.document(stmts))
    if over:
        raise HTTPException(
            status_code=403,
            detail=f"You cannot grant or change a role that carries more than you hold: {over}",
        )
