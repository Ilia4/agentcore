from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, union
from sqlalchemy.dialects.postgresql import insert

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, AuditLog, Setting
from agentcore.identity.accounts import (
    REGISTRATION_SETTING,
    Mode,
    audit,
    configured_mode,
    lock_user,
    require_owner,
    revoke_sessions,
)
from agentcore.identity.models import UiSession, User
from agentcore.identity.sessions import Authenticated, CsrfProtected
from agentcore.registry.models import Skill
from agentcore.scripts.models import Script

router = APIRouter(prefix="/api/v1/admin/access", tags=["access"])
AccountStatus = Literal["pending", "active", "rejected", "suspended"]
MAX_PAGE = 100


class Account(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    display_name: str | None
    registration_comment: str | None
    role_name: str
    status: AccountStatus
    is_platform_owner: bool
    created_at: datetime
    reviewed_at: datetime | None
    last_login_at: datetime | None
    active_sessions: int = 0
    projects: list[str] = []


class Accounts(BaseModel):
    items: list[Account]
    total: int


class AccountChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["admin", "reviewer", "viewer"] | None = None
    status: Literal["active", "suspended"] | None = None


class AccessMode(BaseModel):
    mode: Mode
    pending: int


class ModeChange(BaseModel):
    mode: Mode


class HistoryEntry(BaseModel):
    timestamp: datetime
    actor_id: UUID | None
    action: str


def _settings(request: Request, db: DbSession) -> AccessMode:
    settings: Settings = request.app.state.settings
    pending = db.scalar(select(func.count(User.id)).where(User.status == "pending")) or 0
    return AccessMode(mode=configured_mode(db, settings.registration_mode), pending=pending)


@router.get("/settings")
def read_settings(request: Request, actor: Authenticated, db: DbSession) -> AccessMode:
    require_owner(actor)
    return _settings(request, db)


@router.put("/settings")
def change_settings(
    payload: ModeChange, request: Request, actor: CsrfProtected, db: DbSession
) -> AccessMode:
    require_owner(actor)
    config = insert(Setting).values(key=REGISTRATION_SETTING, value={"mode": payload.mode})
    db.execute(
        config.on_conflict_do_update(
            index_elements=[Setting.key], set_={"value": config.excluded.value}
        )
    )
    audit(db, actor.user.id, actor.user, "registration_mode_changed")
    db.commit()
    return _settings(request, db)


@router.get("/users")
def users(
    actor: Authenticated,
    db: DbSession,
    status: AccountStatus | None = None,
    identity: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 25,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> Accounts:
    require_owner(actor)
    query = select(User)
    if status:
        query = query.where(User.status == status)
    if identity:
        query = query.where(User.id == identity)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    page = db.scalars(
        query.order_by(User.created_at.desc(), User.id).offset(offset).limit(limit)
    ).all()
    ids = [user.id for user in page]
    counts = {
        user_id: count
        for user_id, count in db.execute(
            select(UiSession.user_id, func.count())
            .where(UiSession.user_id.in_(ids), UiSession.expires_at > datetime.now(UTC))
            .group_by(UiSession.user_id)
        )
    }
    projects: defaultdict[UUID, list[str]] = defaultdict(list)
    sources = union(
        select(Agent.owner_id, Agent.project_slug).where(Agent.owner_id.in_(ids)),
        select(Skill.owner_id, Skill.project_slug).where(Skill.owner_id.in_(ids)),
        select(Script.owner_id, Script.project_slug).where(Script.owner_id.in_(ids)),
    ).subquery()
    for owner, slug in db.execute(select(sources).order_by(sources.c.project_slug)):
        if owner is not None and slug is not None:
            projects[owner].append(slug)
    return Accounts(
        total=total,
        items=[
            Account.model_validate(user).model_copy(
                update={
                    "active_sessions": counts.get(user.id, 0) if user.can_sign_in else 0,
                    "projects": projects[user.id],
                }
            )
            for user in page
        ],
    )


@router.patch("/users/{identity}")
def update_user(
    identity: UUID, payload: AccountChange, actor: CsrfProtected, db: DbSession
) -> Account:
    require_owner(actor)
    user = lock_user(db, identity)
    if user.is_platform_owner:
        raise ApiError(409, "owner_protected", "Platform owner access is protected.")
    if user.status not in ("active", "suspended") or (
        payload.status is None and payload.role is None
    ):
        raise ApiError(409, "account_unavailable", "This account cannot be updated.")
    desired_role = payload.role or user.role_name
    desired_status = payload.status or user.status
    if (desired_role, desired_status) != (user.role_name, user.status):
        user.role_name = desired_role
        user.status = desired_status
        user.is_active = desired_status == "active"
        revoke_sessions(db, user)
        audit(db, actor.user.id, user, "account_updated")
        db.commit()
    return Account.model_validate(user)


@router.post("/users/{identity}/revoke-sessions", status_code=204)
def invalidate_sessions(identity: UUID, actor: CsrfProtected, db: DbSession) -> None:
    require_owner(actor)
    user = lock_user(db, identity)
    revoke_sessions(db, user)
    audit(db, actor.user.id, user, "sessions_revoked")
    db.commit()


@router.get("/users/{identity}/history")
def history(
    identity: UUID,
    actor: Authenticated,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 25,
) -> list[HistoryEntry]:
    require_owner(actor)
    if db.get(User, identity) is None:
        raise ApiError(404, "not_found", "Account not found.")
    items = db.scalars(
        select(AuditLog)
        .where(
            AuditLog.action.startswith("identity."),
            (AuditLog.details["user_id"].astext == str(identity))
            | (
                (AuditLog.action == "identity.admin_bootstrapped") & (AuditLog.actor_id == identity)
            ),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id)
        .limit(limit)
    )
    return [
        HistoryEntry(timestamp=item.created_at, actor_id=item.actor_id, action=item.action)
        for item in items
    ]
