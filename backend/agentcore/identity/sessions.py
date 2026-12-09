import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest
from typing import Annotated

from fastapi import Depends, Request

from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.identity.models import UiSession, User

SESSION_COOKIE = "agentcore_session"
CSRF_COOKIE = "agentcore_csrf"
CSRF_HEADER = "X-CSRF-Token"
CLIENT_HEADER = "X-AgentCore-Request"


def digest_token(token: str | None) -> str | None:
    if token is None or re.fullmatch(r"[A-Za-z0-9_-]{43}", token) is None:
        return None
    return sha256(token.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class Principal:
    user: User
    session: UiSession


def authenticated(request: Request, db: DbSession) -> Principal:
    digest = digest_token(request.cookies.get(SESSION_COOKIE))
    session = db.get(UiSession, digest) if digest is not None else None
    user = db.get(User, session.user_id) if session is not None else None
    if (
        session is None
        or session.expires_at <= datetime.now(UTC)
        or user is None
        or not user.can_sign_in
    ):
        raise ApiError(401, "unauthenticated", "Sign in to continue.")
    return Principal(user, session)


Authenticated = Annotated[Principal, Depends(authenticated)]


def require_roles(*allowed: str) -> Callable[[Principal], Principal]:
    def authorize(principal: Authenticated) -> Principal:
        if principal.user.role_name not in allowed:
            raise ApiError(403, "forbidden", "You do not have permission.")
        return principal

    return authorize


def protect_csrf(request: Request, principal: Authenticated) -> Principal:
    digest = digest_token(request.headers.get(CSRF_HEADER))
    if digest is None or not compare_digest(digest, principal.session.csrf_hash):
        raise ApiError(403, "invalid_csrf", "CSRF token is missing or invalid.")
    return principal


CsrfProtected = Annotated[Principal, Depends(protect_csrf)]
