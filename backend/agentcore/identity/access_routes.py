from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, model_validator
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.identity.accounts import (
    Mode,
    audit,
    configured_mode,
    lock_user,
    public_mutation,
    replace_password,
    require_owner,
    review_registration,
)
from agentcore.identity.models import PasswordReset, RegistrationInvite, User
from agentcore.identity.notifications import RegistrationNotice
from agentcore.identity.passwords import USERNAME_PATTERN, password_hasher, verify_password
from agentcore.identity.sessions import CsrfProtected, digest_token

router = APIRouter(prefix="/api/v1", tags=["access"])
Password = Annotated[SecretStr, Field(min_length=14, max_length=256)]
Token = Annotated[str, StringConstraints(min_length=43, max_length=43)]


class Register(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=USERNAME_PATTERN, max_length=64)
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    password: Password
    confirm_password: Password
    comment: str | None = Field(default=None, max_length=500)
    invite: Token | None = None

    @model_validator(mode="after")
    def matching_passwords(self) -> "Register":
        if self.password != self.confirm_password:
            raise ValueError("Passwords must match.")
        return self


class RegistrationOptions(BaseModel):
    mode: Mode


class RegistrationReceipt(BaseModel):
    status: Literal["pending"] = "pending"


class RegistrationDecision(BaseModel):
    status: Literal["active", "rejected"]


class ChangePassword(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=256)
    password: Password


class RecoverPassword(BaseModel):
    token: Token
    password: Password


class IssuedToken(BaseModel):
    token: str
    expires_at: datetime


def registration_mode(request: Request, db: DbSession) -> Mode:
    settings: Settings = request.app.state.settings
    return configured_mode(db, settings.registration_mode)


@router.get("/auth/registration")
def registration_options(
    request: Request, response: Response, db: DbSession
) -> RegistrationOptions:
    response.headers["Cache-Control"] = "no-store"
    return RegistrationOptions(mode=registration_mode(request, db))


@router.post("/auth/registration", status_code=202)
def register(payload: Register, request: Request, db: DbSession) -> RegistrationReceipt:
    public_mutation(request, db, "registration", 6)
    mode = registration_mode(request, db)
    if mode == "closed":
        raise ApiError(403, "registration_closed", "Registration is currently closed.")
    invite = None
    now = datetime.now(UTC)
    if mode == "invite_only":
        digest = digest_token(payload.invite)
        if digest is not None:
            invite = db.scalar(
                select(RegistrationInvite)
                .where(RegistrationInvite.token_hash == digest)
                .with_for_update()
            )
        if invite is None or invite.expires_at <= now or invite.used_at is not None:
            raise ApiError(403, "invalid_invite", "The invitation is invalid or expired.")

    identity = db.scalar(
        insert(User)
        .values(
            username=payload.username,
            display_name=payload.name,
            password_hash=password_hasher.hash(payload.password.get_secret_value()),
            registration_comment=payload.comment,
            role_name="viewer",
            is_active=False,
            status="pending",
        )
        .on_conflict_do_nothing(index_elements=[User.username])
        .returning(User.id)
    )
    if identity is not None:
        if invite is not None:
            invite.used_at = now
        user = lock_user(db, identity)
        audit(db, None, user, "registration_requested")
        db.add(RegistrationNotice(user_id=identity, expires_at=now + timedelta(days=1)))
    db.commit()
    return RegistrationReceipt()


@router.post("/admin/access/invitations", status_code=201)
def issue_invitation(response: Response, principal: CsrfProtected, db: DbSession) -> IssuedToken:
    require_owner(principal)
    secret = token_urlsafe(32)
    expiry = datetime.now(UTC) + timedelta(days=2)
    digest = digest_token(secret)
    assert digest is not None
    db.add(RegistrationInvite(token_hash=digest, expires_at=expiry, issuer_id=principal.user.id))
    audit(db, principal.user.id, principal.user, "registration_invite_issued")
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return IssuedToken(token=secret, expires_at=expiry)


@router.post("/admin/access/registrations/{identity}/decision")
def decide(
    identity: UUID,
    payload: RegistrationDecision,
    principal: CsrfProtected,
    db: DbSession,
) -> RegistrationDecision:
    require_owner(principal)
    review_registration(db, identity, payload.status, principal.user.id)
    db.commit()
    return payload


@router.post("/auth/password/change", status_code=204)
def change_password(payload: ChangePassword, principal: CsrfProtected, db: DbSession) -> None:
    user = lock_user(db, principal.user.id)
    if not user.can_sign_in or not verify_password(
        user.password_hash, payload.current_password.get_secret_value()
    ):
        raise ApiError(401, "invalid_credentials", "Current password is invalid.")
    replace_password(db, user, payload.password.get_secret_value())
    audit(db, user.id, user, "password_changed")
    db.commit()


@router.post("/admin/access/users/{identity}/password-reset", status_code=201)
def issue_reset(
    identity: UUID, response: Response, principal: CsrfProtected, db: DbSession
) -> IssuedToken:
    require_owner(principal)
    user = lock_user(db, identity)
    if not user.can_sign_in:
        raise ApiError(409, "account_unavailable", "The account is inactive.")
    secret = token_urlsafe(32)
    digest = digest_token(secret)
    assert digest is not None
    expiry = datetime.now(UTC) + timedelta(minutes=30)
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == identity))
    db.add(PasswordReset(token_hash=digest, expires_at=expiry, user_id=identity))
    audit(db, principal.user.id, user, "password_reset_issued")
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return IssuedToken(token=secret, expires_at=expiry)


@router.post("/auth/password/recover", status_code=204)
def recover(payload: RecoverPassword, request: Request, db: DbSession) -> None:
    public_mutation(request, db, "password_recover", 8)
    digest = digest_token(payload.token)
    identity = db.scalar(select(PasswordReset.user_id).where(PasswordReset.token_hash == digest))
    if identity is None:
        raise ApiError(403, "invalid_reset", "The recovery token is invalid or expired.")
    user = lock_user(db, identity)
    reset = db.get(PasswordReset, digest) if digest is not None else None
    if reset is None or reset.expires_at <= datetime.now(UTC) or not user.can_sign_in:
        raise ApiError(403, "invalid_reset", "The recovery token is invalid or expired.")
    replace_password(db, user, payload.password.get_secret_value())
    audit(db, user.id, user, "password_recovered")
    db.commit()
