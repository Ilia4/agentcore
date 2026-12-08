from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID

import pytest
from pydantic import SecretStr

from agentcore.api.errors import ApiError
from agentcore.db.connection import Database
from agentcore.db.models import Agent
from agentcore.gateway.registry import create_invitation, redeem_invitation
from agentcore.identity.models import User


def test_one_time_invitation_concurrent_and_scoped(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    with database.session.begin() as db:
        owner = User(username="synthetic-owner", password_hash="synthetic-only", role_name="admin")
        db.add(owner)
        db.flush()
        invitation, raw = create_invitation(
            db, owner_id=owner.id, project_slug="alpha", scopes=["events:write"]
        )
        assert invitation.token_hash != raw
    barrier = Barrier(2)

    def enroll(_: int) -> str:
        barrier.wait()
        try:
            with database.session.begin() as db:
                agent = redeem_invitation(
                    db,
                    token=raw,
                    name="synthetic bot",
                    runtime="hermes",
                    runtime_version="0.21.6",
                    model_name=None,
                    capabilities=[],
                )
                return str(agent.id)
        except ApiError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(enroll, range(2)))
    assert results.count("invalid_invitation") == 1
    assert len(set(results)) == 2
    with database.session() as db:
        agent = db.get(Agent, UUID(next(x for x in results if x != "invalid_invitation")))
        assert agent is not None and agent.project_slug == "alpha" and agent.owner_id == owner.id
    database.engine.dispose()


def test_invalid_invitation_bounds(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    with database.session.begin() as db:
        owner = User(username="synthetic-admin", password_hash="synthetic-only", role_name="admin")
        db.add(owner)
        db.flush()
        with pytest.raises(ValueError):
            create_invitation(
                db, owner_id=owner.id, project_slug="../other", scopes=["events:write"]
            )
        with pytest.raises(ValueError):
            create_invitation(
                db, owner_id=owner.id, project_slug="alpha", scopes=["events:write", "events:write"]
            )
        with pytest.raises(ApiError):
            redeem_invitation(
                db,
                token="invalid",
                name="bot",
                runtime="hermes",
                runtime_version=None,
                model_name=None,
                capabilities=[],
            )
    database.engine.dispose()
