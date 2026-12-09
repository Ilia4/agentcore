from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal, cast
from uuid import UUID

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.models import AuditLog, Setting
from agentcore.gateway.limits import rate_limit
from agentcore.identity.models import PasswordReset, UiSession, User
from agentcore.identity.passwords import password_hasher
from agentcore.identity.sessions import CLIENT_HEADER, Principal

Mode = Literal["closed", "approval_required", "invite_only"]
REGISTRATION_SETTING = "identity.registration_mode"


def configured_mode(db: Session, fallback: Mode) -> Mode:
    record = db.get(Setting, REGISTRATION_SETTING)
    if record is None:
        return fallback
    mode = record.value.get("mode")
    if mode in ("closed", "approval_required", "invite_only"):
        return cast(Mode, mode)
    return "closed"


def public_mutation(request: Request, db: Session, action: str, maximum: int) -> None:
    if request.headers.get(CLIENT_HEADER) != "1":
        raise ApiError(403, "invalid_csrf", "Use the AgentCore request header.")
    rate_limit(db, subject="identity:ingress", action=action, maximum=maximum)


def username_limit(db: Session, username: str) -> None:
    subject = sha256(username.encode()).hexdigest()
    rate_limit(db, subject=f"identity:{subject}", action="login", maximum=8)


def require_owner(principal: Principal) -> None:
    if principal.user.role_name != "admin" or not principal.user.is_platform_owner:
        raise ApiError(403, "forbidden", "Platform owner permission is required.")


def lock_user(db: Session, target: UUID) -> User:
    user = db.scalar(
        select(User)
        .where(User.id == target)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise ApiError(404, "not_found", "Account not found.")
    return user


def audit(db: Session, actor_id: UUID | None, target: User, action: str) -> None:
    db.add(
        AuditLog(
            actor_id=actor_id, action=f"identity.{action}", details={"user_id": str(target.id)}
        )
    )


def review_registration(
    db: Session, target: UUID, decision: Literal["active", "rejected"], actor_id: UUID | None
) -> User:
    user = lock_user(db, target)
    if user.status != "pending":
        raise ApiError(
            409, "registration_already_reviewed", "The registration was already reviewed."
        )
    user.status = decision
    user.is_active = decision == "active"
    user.reviewed_at = datetime.now(UTC)
    audit(db, actor_id, user, f"registration_{decision}")
    return user


def revoke_sessions(db: Session, user: User) -> None:
    db.execute(delete(UiSession).where(UiSession.user_id == user.id))


def replace_password(db: Session, user: User, password: str) -> None:
    user.password_hash = password_hasher.hash(password)
    revoke_sessions(db, user)
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
