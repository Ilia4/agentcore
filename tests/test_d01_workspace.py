from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import select

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import Agent
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.identity.models import User
from agentcore.identity.passwords import password_hasher
from agentcore.main import create_app
from agentcore.registry.models import Skill
from agentcore.workspace.service_health import write_heartbeat

PASSWORD = "synthetic-only workspace passphrase"
SEARCH = "/api/v1/workspace/search"
PROJECTS = "/api/v1/workspace/projects"
OVERVIEW = "/api/v1/workspace/overview"
SYSTEM = "/api/v1/workspace/system"


def signin(client, name):
    return client.post(
        "/api/v1/auth/session",
        headers={"X-AgentCore-Request": "1"},
        json={"username": name, "password": PASSWORD},
    )


def test_workspace_search_retains_owner_project_and_role_boundaries(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-operator", PASSWORD)
    with database.session.begin() as db:
        admin_id = db.scalar(select(User.id))
        viewer = User(
            username="synthetic-collaborator",
            password_hash=password_hasher.hash(PASSWORD),
            role_name="viewer",
        )
        db.add(viewer)
        db.flush()
        db.add_all(
            [
                Agent(
                    name="Synthetic Excel agent",
                    runtime="hermes",
                    owner_id=admin_id,
                    project_slug="synthetic-alpha",
                ),
                Agent(
                    name="Synthetic Excel hidden agent",
                    runtime="hermes",
                    owner_id=viewer.id,
                    project_slug="synthetic-alpha",
                ),
                Skill(
                    tool_id="synthetic_excel_alpha",
                    owner_id=admin_id,
                    project_slug="synthetic-alpha",
                ),
                Skill(
                    tool_id="synthetic_excel_beta", owner_id=admin_id, project_slug="synthetic-beta"
                ),
                Skill(
                    tool_id="synthetic_excel_private",
                    owner_id=viewer.id,
                    project_slug="synthetic-private",
                ),
            ]
        )
    app = create_app(Settings(database_url=migrated_db))
    with TestClient(app) as admin, TestClient(app) as viewer:
        assert admin.get(SEARCH, params={"q": "excel"}).status_code == 401
        assert signin(admin, "synthetic-operator").status_code == 200
        assert signin(viewer, "synthetic-collaborator").status_code == 200
        hits = admin.get(SEARCH, params={"q": "EXCEL", "project": "synthetic-alpha"})
        assert hits.status_code == 200, hits.text
        assert {hit["title"] for hit in hits.json()} == {
            "Synthetic Excel agent",
            "synthetic_excel_alpha",
        }
        assert admin.get(SEARCH, params={"q": "%%"}).json() == []
        assert admin.get(PROJECTS).json()["items"] == ["synthetic-alpha", "synthetic-beta"]
        private_preview = admin.get(
            OVERVIEW, params={"project": "synthetic-alpha", "synthetic": True}
        )
        assert private_preview.status_code == 200, private_preview.text
        dashboard = private_preview.json()
        assert dashboard["agents"] == 1
        assert dashboard["usage"]["total_tokens"] is None
        assert dashboard["series"] == []
        assert dashboard["pending_count"] == 0
        assert dashboard["reuse_rate"] is None
        production_dashboard = admin.get(OVERVIEW).json()
        assert production_dashboard["synthetic"] is False
        assert production_dashboard["agents"] == 0
        assert production_dashboard["usage"]["total_tokens"] is None
        synthetic_dashboard = admin.get(OVERVIEW, params={"synthetic": True}).json()
        assert synthetic_dashboard["synthetic"] is True
        assert synthetic_dashboard["agents"] == 1
        assert admin.get(OVERVIEW, params={"project": "synthetic-alpha"}).status_code == 422
        assert viewer.get(OVERVIEW).json()["agents"] == 0
        assert [hit["title"] for hit in viewer.get(SEARCH, params={"q": "excel"}).json()] == [
            "synthetic_excel_private",
        ]
    database.engine.dispose()


def test_system_information_is_owner_only_and_uses_observed_heartbeats(migrated_db):
    now = datetime.now(UTC)
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-system-owner", PASSWORD)
    with database.session.begin() as db:
        db.add(
            User(
                username="synthetic-other-admin",
                password_hash=password_hasher.hash(PASSWORD),
                role_name="admin",
            )
        )
        write_heartbeat(db, "worker", now)
    settings = Settings(
        database_url=migrated_db, telegram_enabled=True, release="a" * 40, deployed_at=now
    )
    app = create_app(settings)
    with TestClient(app) as owner, TestClient(app) as other:
        assert owner.get(SYSTEM).status_code == 401
        assert signin(other, "synthetic-other-admin").status_code == 200
        assert other.get(SYSTEM).status_code == 403
        assert signin(owner, "synthetic-system-owner").status_code == 200
        first = owner.get(SYSTEM)
        assert first.status_code == 200
        info = first.json()
        assert info["commit"] == "a" * 40
        assert datetime.fromisoformat(info["deployed_at"]) == now
        assert info["database_version"] and info["app_version"]
        alembic = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        assert info["migrations"] == ScriptDirectory.from_config(alembic).get_heads()
        assert info["services"] == {
            "api": "healthy",
            "database": "healthy",
            "worker": "healthy",
            "telegram": "unknown",
        }
        with database.session.begin() as db:
            write_heartbeat(db, "worker", now - timedelta(minutes=3))
            write_heartbeat(db, "telegram", now)
        updated = owner.get(OVERVIEW).json()["services"]
        assert updated == {"worker": "stale", "telegram": "healthy", "bridge": "unknown"}
    database.engine.dispose()
