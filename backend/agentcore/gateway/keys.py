from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.models import Agent
from agentcore.gateway.models import AgentKey, Invitation
from agentcore.gateway.registry import SCOPES
from agentcore.identity.sessions import digest_token


@dataclass(frozen=True)
class AgentPrincipal:
    agent: Agent
    key: AgentKey


def issue_key(
    db: Session, *, agent: Agent, scopes: list[str], days: int = 30
) -> tuple[AgentKey, str]:
    invitation = db.scalar(select(Invitation).where(Invitation.agent_id == agent.id))
    if agent.status != "active" or invitation is None:
        raise ApiError(403, "agent_inactive", "Agent is not active.")
    if not scopes or len(scopes) != len(set(scopes)) or not set(scopes) <= SCOPES:
        raise ValueError("Invalid key scopes.")
    if not set(scopes) <= set(invitation.scopes) or not 1 <= days <= 90:
        raise ValueError("Key exceeds invitation permissions or lifetime.")
    raw = token_urlsafe(32)
    digest = digest_token(raw)
    assert digest is not None
    key = AgentKey(
        agent_id=agent.id,
        token_hash=digest,
        scopes=sorted(scopes),
        expires_at=datetime.now(UTC) + timedelta(days=days),
    )
    db.add(key)
    db.flush()
    return key, raw


def rotate_key(db: Session, *, agent: Agent, key_id: UUID) -> tuple[AgentKey, str]:
    old = db.scalar(
        select(AgentKey)
        .where(AgentKey.id == key_id, AgentKey.agent_id == agent.id)
        .with_for_update()
    )
    if old is None or old.revoked_at is not None or old.expires_at <= datetime.now(UTC):
        raise ApiError(404, "key_not_found", "Active key was not found.")
    old.revoked_at = datetime.now(UTC)
    return issue_key(db, agent=agent, scopes=old.scopes)


def revoke_key(db: Session, *, agent: Agent, key_id: UUID) -> None:
    key = db.scalar(
        select(AgentKey)
        .where(AgentKey.id == key_id, AgentKey.agent_id == agent.id)
        .with_for_update()
    )
    if key is None:
        raise ApiError(404, "key_not_found", "Key was not found.")
    if key.revoked_at is None:
        key.revoked_at = datetime.now(UTC)


def revoke_all(db: Session, *, agent: Agent) -> None:
    for key in db.scalars(
        select(AgentKey)
        .where(AgentKey.agent_id == agent.id, AgentKey.revoked_at.is_(None))
        .with_for_update()
    ):
        key.revoked_at = datetime.now(UTC)


def authenticate_agent(db: Session, token: str | None) -> AgentPrincipal:
    digest = digest_token(token)
    key = db.scalar(select(AgentKey).where(AgentKey.token_hash == digest)) if digest else None
    agent = db.get(Agent, key.agent_id) if key else None
    if (
        key is None
        or key.revoked_at is not None
        or key.expires_at <= datetime.now(UTC)
        or agent is None
        or agent.status != "active"
    ):
        raise ApiError(401, "invalid_agent_key", "Agent key is invalid or expired.")
    return AgentPrincipal(agent, key)


def require_scope(principal: AgentPrincipal, scope: str) -> None:
    if scope not in principal.key.scopes:
        raise ApiError(403, "missing_scope", "Agent key lacks the required scope.")
