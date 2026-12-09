from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.identity.accounts import public_mutation, username_limit
from agentcore.identity.models import UiSession, User
from agentcore.identity.passwords import USERNAME_PATTERN, password_hasher, verify_password
from agentcore.identity.sessions import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    Authenticated,
    CsrfProtected,
    digest_token,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class Credentials(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class Profile(BaseModel):
    id: UUID
    username: str
    role: str


def _profile(user: User) -> Profile:
    return Profile(id=user.id, username=user.username, role=user.role_name)


@router.post("/session")
def login(credentials: Credentials, request: Request, response: Response, db: DbSession) -> Profile:
    public_mutation(request, db, "login", 30)
    username_limit(db, credentials.username)
    user = db.scalar(select(User).where(User.username == credentials.username).with_for_update())
    if not verify_password(user.password_hash if user else None, credentials.password) or (
        user is None or not user.can_sign_in
    ):
        raise ApiError(401, "invalid_credentials", "Username or password is invalid.")

    if password_hasher.check_needs_rehash(user.password_hash):
        user.password_hash = password_hasher.hash(credentials.password)
    settings: Settings = request.app.state.settings
    lifetime = settings.session_lifetime_seconds
    now = datetime.now(UTC)
    user.last_login_at = now
    db.execute(delete(UiSession).where(UiSession.user_id == user.id, UiSession.expires_at <= now))
    if old_digest := digest_token(request.cookies.get(SESSION_COOKIE)):
        db.execute(delete(UiSession).where(UiSession.token_hash == old_digest))
    token, csrf = token_urlsafe(32), token_urlsafe(32)
    token_hash, csrf_hash = digest_token(token), digest_token(csrf)
    assert token_hash is not None and csrf_hash is not None
    db.add(
        UiSession(
            user_id=user.id,
            token_hash=token_hash,
            csrf_hash=csrf_hash,
            expires_at=now + timedelta(seconds=lifetime),
        )
    )
    db.commit()
    secure = settings.environment == "production"
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        SESSION_COOKIE, token, max_age=lifetime, httponly=True, secure=secure, samesite="strict"
    )
    response.set_cookie(CSRF_COOKIE, csrf, max_age=lifetime, secure=secure, samesite="strict")
    return _profile(user)


@router.get("/session")
def session_profile(response: Response, principal: Authenticated) -> Profile:
    response.headers["Cache-Control"] = "no-store"
    return _profile(principal.user)


@router.delete("/session", status_code=204)
def logout(request: Request, response: Response, principal: CsrfProtected, db: DbSession) -> None:
    db.delete(principal.session)
    db.commit()
    settings: Settings = request.app.state.settings
    secure = settings.environment == "production"
    response.headers["Cache-Control"] = "no-store"
    response.delete_cookie(SESSION_COOKIE, httponly=True, secure=secure, samesite="strict")
    response.delete_cookie(CSRF_COOKIE, secure=secure, samesite="strict")
