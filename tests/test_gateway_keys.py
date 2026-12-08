from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from agentcore.api.errors import ApiError
from agentcore.db.connection import Database
from agentcore.gateway.keys import (
    authenticate_agent,
    issue_key,
    require_scope,
    revoke_all,
    revoke_key,
    rotate_key,
)
from agentcore.gateway.models import AgentKey
from agentcore.gateway.registry import create_invitation, redeem_invitation
from agentcore.identity.models import User


def test_per_instance_keys_rotation_revocation_and_scope(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    with database.session.begin() as db:
        owner = User(
            username="synthetic-key-owner", password_hash="synthetic-only", role_name="admin"
        )
        db.add(owner)
        db.flush()
        agents = []
        for project in ("alpha", "beta"):
            _, invite = create_invitation(
                db, owner_id=owner.id, project_slug=project, scopes=["events:write", "tools:search"]
            )
            agents.append(
                redeem_invitation(
                    db,
                    token=invite,
                    name=f"synthetic-{project}",
                    runtime="hermes",
                    runtime_version=None,
                    model_name=None,
                    capabilities=[],
                )
            )
        first_key, first_raw = issue_key(db, agent=agents[0], scopes=["events:write"])
        second_key, second_raw = issue_key(db, agent=agents[1], scopes=["events:write"])
        assert first_raw != second_raw
        assert first_key.token_hash != first_raw
        with pytest.raises(ValueError):
            issue_key(db, agent=agents[0], scopes=["tools:execute"])
        rotated, rotated_raw = rotate_key(db, agent=agents[0], key_id=first_key.id)
        assert rotated.id != first_key.id
    with database.session.begin() as db:
        with pytest.raises(ApiError):
            authenticate_agent(db, first_raw)
        principal = authenticate_agent(db, rotated_raw)
        assert principal.agent.project_slug == "alpha"
        with pytest.raises(ApiError) as denied:
            require_scope(principal, "tools:search")
        assert denied.value.status == 403
        assert authenticate_agent(db, second_raw).agent.project_slug == "beta"
        revoke_key(db, agent=principal.agent, key_id=rotated.id)
        revoke_all(db, agent=agents[1])
    with database.session() as db:
        for raw in (rotated_raw, second_raw):
            with pytest.raises(ApiError):
                authenticate_agent(db, raw)
        assert db.scalar(select(AgentKey).where(AgentKey.id == second_key.id)) is not None
    database.engine.dispose()


def test_expired_key_rejected(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    with database.session.begin() as db:
        owner = User(
            username="synthetic-expiry-owner", password_hash="synthetic-only", role_name="admin"
        )
        db.add(owner)
        db.flush()
        _, invite = create_invitation(
            db, owner_id=owner.id, project_slug="alpha", scopes=["events:write"]
        )
        agent = redeem_invitation(
            db,
            token=invite,
            name="synthetic",
            runtime="openclaw",
            runtime_version=None,
            model_name=None,
            capabilities=[],
        )
        key, raw = issue_key(db, agent=agent, scopes=["events:write"])
        key.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    with database.session() as db:
        with pytest.raises(ApiError):
            authenticate_agent(db, raw)
    database.engine.dispose()
