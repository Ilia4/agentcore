import re
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.ai.scopes import AI_SCOPES
from agentcore.api.errors import ApiError
from agentcore.db.models import Agent
from agentcore.gateway.models import Invitation
from agentcore.identity.sessions import digest_token

SCOPES = (
    frozenset({"tools:search", "tools:execute", "scripts:submit", "events:write", "skills:submit"})
    | AI_SCOPES
)
PROJECT_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,62}[a-z0-9]$|[a-z]$")


def create_invitation(
    db: Session, *, owner_id: UUID, project_slug: str, scopes: list[str], hours: int = 24
) -> tuple[Invitation, str]:
    if PROJECT_PATTERN.fullmatch(project_slug) is None or not set(scopes) <= SCOPES:
        raise ValueError("Invalid project or scopes.")
    if set(scopes) & AI_SCOPES and not set(scopes) <= AI_SCOPES:
        raise ValueError("Bridge scopes require a dedicated invitation.")
    if not scopes or len(scopes) != len(set(scopes)) or not 1 <= hours <= 168:
        raise ValueError("Invitation requires unique scopes and a bounded lifetime.")
    raw = token_urlsafe(32)
    digest = digest_token(raw)
    assert digest is not None
    invitation = Invitation(
        token_hash=digest,
        owner_id=owner_id,
        project_slug=project_slug,
        scopes=sorted(scopes),
        expires_at=datetime.now(UTC) + timedelta(hours=hours),
    )
    db.add(invitation)
    db.flush()
    return invitation, raw


def redeem_invitation(
    db: Session,
    *,
    token: str,
    name: str,
    runtime: str,
    runtime_version: str | None,
    model_name: str | None,
    capabilities: list[str],
) -> Agent:
    digest = digest_token(token)
    invitation = (
        db.scalar(select(Invitation).where(Invitation.token_hash == digest).with_for_update())
        if digest
        else None
    )
    if (
        invitation is None
        or invitation.consumed_at is not None
        or invitation.revoked_at is not None
        or invitation.expires_at <= datetime.now(UTC)
    ):
        raise ApiError(403, "invalid_invitation", "Invitation is invalid or expired.")
    if invitation.installation_protocol is not None and (
        runtime != "hermes"
        or f"agentcore-protocol:{invitation.installation_protocol}" not in capabilities
        or f"agentcore-kind:{invitation.installation_kind}" not in capabilities
        or name != invitation.installation_name
    ):
        raise ApiError(403, "invalid_invitation", "Invitation is bound to another setup.")
    agent = Agent(
        name=name,
        runtime=runtime,
        runtime_version=runtime_version,
        model_name=model_name,
        owner_id=invitation.owner_id,
        project_slug=invitation.project_slug,
        capabilities=capabilities,
        status="active",
    )
    db.add(agent)
    db.flush()
    invitation.agent_id = agent.id
    invitation.consumed_at = datetime.now(UTC)
    return agent
