from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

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
from agentcore.jobs.models import Job
from agentcore.main import create_app
from agentcore.patterns.models import AnalysisRun
from agentcore.registry.models import Skill
from agentcore.workspace.notifications import claim_digest
from agentcore.workspace.service_health import write_heartbeat

PASSWORD = "synthetic-only workspace passphrase"
SEARCH = "/api/v1/workspace/search"
PROJECTS = "/api/v1/workspace/projects"
OVERVIEW = "/api/v1/workspace/overview"
SYSTEM = "/api/v1/workspace/system"
JOBS = "/api/v1/workspace/job-index"
TRENDS = "/api/v1/workspace/trends"
AGENTS = "/api/v1/workspace/agents"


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
        trend = admin.get(TRENDS, params={"project": "synthetic-alpha", "synthetic": True})
        assert trend.status_code == 200, trend.text
        assert trend.json() == {
            "synthetic": True,
            "counts": [],
            "evaluations": [],
            "evaluation_truncated": False,
        }
        assert admin.get(TRENDS, params={"project": "synthetic-alpha"}).status_code == 422
        private_preview = admin.get(
            OVERVIEW, params={"project": "synthetic-alpha", "synthetic": True}
        )
        assert private_preview.status_code == 200, private_preview.text
        dashboard = private_preview.json()
        assert dashboard["agents"] == 1
        assert dashboard["registered_agents"] == 1
        assert dashboard["unknown_agents"] == 1
        assert dashboard["online_agents"] == 0
        assert dashboard["script_runs"] == 0
        assert dashboard["groups"] == 0
        assert dashboard["measured_economy"] is None
        assert [row["kind"] for row in dashboard["operational_activity"]] == ["agent.registered"]
        assert dashboard["usage"]["total_tokens"] is None
        assert dashboard["series"] == []
        assert dashboard["pending_count"] == 0
        assert dashboard["reuse_rate"] is None
        production_dashboard = admin.get(OVERVIEW).json()
        assert production_dashboard["synthetic"] is False
        assert production_dashboard["agents"] == 0
        assert production_dashboard["operational_activity"] == []
        assert production_dashboard["measured_economy"]["gross_tokens"] is None
        assert production_dashboard["usage"]["total_tokens"] is None
        synthetic_dashboard = admin.get(OVERVIEW, params={"synthetic": True}).json()
        assert synthetic_dashboard["synthetic"] is True
        assert synthetic_dashboard["agents"] == 1
        assert admin.get(OVERVIEW, params={"project": "synthetic-alpha"}).status_code == 422
        assert viewer.get(OVERVIEW).json()["agents"] == 0
        assert not viewer.get(OVERVIEW, params={"synthetic": True}).json()["operational_activity"]
        assert [hit["title"] for hit in viewer.get(SEARCH, params={"q": "excel"}).json()] == [
            "synthetic_excel_private",
        ]
    database.engine.dispose()


def test_overview_heartbeat_and_registration_have_different_denominators(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-heartbeat-owner", PASSWORD)
    now = datetime.now(UTC)
    with database.session.begin() as db:
        owner = db.scalar(select(User.id))
        for label, status, heartbeat in (
            ("online", "active", now - timedelta(seconds=20)),
            ("stale", "active", now - timedelta(minutes=10)),
            ("unknown", "active", None),
            ("disabled", "disabled", now - timedelta(seconds=20)),
            ("revoked", "revoked", now - timedelta(seconds=20)),
        ):
            db.add(
                Agent(
                    name=f"synthetic-{label}",
                    owner_id=owner,
                    project_slug="synthetic-heartbeats",
                    runtime="hermes",
                    status=status,
                    last_heartbeat_at=heartbeat,
                )
            )
    with TestClient(create_app(Settings(database_url=migrated_db))) as client:
        assert signin(client, "synthetic-heartbeat-owner").status_code == 200
        response = client.get(
            OVERVIEW, params={"project": "synthetic-heartbeats", "synthetic": True}
        )
        assert response.status_code == 200, response.text
        counts = response.json()
        assert (counts["registered_agents"], counts["agents"]) == (5, 3)
        assert (counts["online_agents"], counts["unknown_agents"]) == (1, 1)
        assert sum(row["kind"] == "agent.heartbeat" for row in counts["operational_activity"]) == 4
        scope = {"project": "synthetic-heartbeats", "synthetic": True}
        listing = client.get(AGENTS, params=scope)
        assert listing.status_code == 200, listing.text
        by_state = {item["state"]: item for item in listing.json()["items"]}
        assert set(by_state) == {"online", "stale", "unknown", "disabled", "revoked"}
        assert client.get(AGENTS, params={**scope, "state": "stale"}).json()["total"] == 1
        identity = by_state["unknown"]["id"]
        details = client.get(f"{AGENTS}/{identity}", params=scope)
        assert details.status_code == 200, details.text
        assert details.json()["agent"]["total_tokens"] is None
        assert details.json()["connection"]["scopes"] == []
        assert details.json()["bridge_enabled"] is None
        assert "token_hash" not in details.text
        assert (
            client.get(
                f"{AGENTS}/{identity}", params={**scope, "project": "synthetic-other"}
            ).status_code
            == 404
        )
        with database.session.begin() as db:
            db.add(
                User(
                    username="synthetic-agent-admin",
                    password_hash=password_hasher.hash(PASSWORD),
                    role_name="admin",
                )
            )
        with TestClient(create_app(Settings(database_url=migrated_db))) as other:
            assert signin(other, "synthetic-agent-admin").status_code == 200
            assert other.get(f"{AGENTS}/{identity}", params=scope).status_code == 404
            assert other.get(f"/api/v1/admin/agents/{identity}").status_code == 404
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
        assert info["observations"]["api"]["source"] == "live"
        assert info["observations"]["worker"]["source"] == "heartbeat"
        assert datetime.fromisoformat(info["observations"]["worker"]["observed_at"]) == now
        assert info["resources"]["memory_used_bytes"] is None
        assert info["resources"]["database_bytes"] > 0
        assert owner.get("/api/v1/workspace/notifications").status_code == 200
        assert owner.get("/api/v1/workspace/notifications/preferences").json() == {
            "telegram": False
        }
        assert other.get("/api/v1/workspace/notifications/preferences").status_code == 403
        policy = owner.get("/api/v1/admin/settings", params={"project": "synthetic-settings"})
        assert policy.status_code == 200, policy.text
        assert policy.json()["execution"]["final_approval_required"] is True
        assert policy.json()["execution"]["isolated_mode_editable"] is False
        assert policy.json()["retention"]["gateway_telemetry_hours"] is None
        assert policy.json()["budget_editable"] is False
        assert policy.json()["budget_status"]["tokens_observed"] is None
        assert "database_url" not in policy.text
        assert (
            owner.put("/api/v1/admin/settings", json={"execution_mode": "isolated"}).status_code
            == 405
        )
        with database.session.begin() as db:
            write_heartbeat(db, "worker", now - timedelta(minutes=3))
            write_heartbeat(db, "telegram", now)
        updated = owner.get(OVERVIEW).json()["services"]
        assert updated == {"worker": "stale", "telegram": "healthy", "bridge": "unknown"}
        preference = "/api/v1/workspace/notifications/preferences"
        assert owner.put(preference, json={"telegram": True}).status_code == 403
        with database.session.begin() as db:
            assert claim_digest(db, settings, now) == []
        assert (
            owner.put(
                preference,
                headers={"X-CSRF-Token": owner.cookies["agentcore_csrf"]},
                json={"telegram": True},
            ).status_code
            == 200
        )
        with database.session.begin() as db:
            assert [item.kind for item in claim_digest(db, settings, now)] == ["component_stale"]
        with database.session.begin() as db:
            assert claim_digest(db, settings, now + timedelta(seconds=10)) == []
    database.engine.dispose()


def test_workspace_jobs_resolve_scope_from_source_records(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-index-owner", PASSWORD)
    with database.session.begin() as db:
        owner = db.scalar(select(User.id))
        other = User(
            username="synthetic-index-other",
            password_hash=password_hasher.hash(PASSWORD),
            role_name="viewer",
        )
        db.add(other)
        db.flush()
        other_owner = other.id
        job_ids = []
        for project, user_id, status in (
            ("synthetic-alpha", owner, "queued"),
            ("synthetic-beta", owner, "succeeded"),
            ("synthetic-alpha", other_owner, "queued"),
        ):
            identity = uuid4()
            job_ids.append(identity)
            db.add(
                Job(
                    id=identity,
                    kind="pattern.analysis",
                    status=status,
                    idempotency_key=str(identity),
                    deadline_at=datetime.now(UTC) + timedelta(minutes=5),
                    payload={"fixture_marker": "synthetic private payload"},
                )
            )
            db.flush()
            db.add(
                AnalysisRun(
                    owner_id=user_id,
                    project_slug=project,
                    job_id=identity,
                    request_key=uuid4(),
                    refresh=False,
                    algorithm="synthetic",
                    threshold=0.8,
                    min_tasks=2,
                )
            )
    with TestClient(create_app(Settings(database_url=migrated_db))) as client:
        assert signin(client, "synthetic-index-owner").status_code == 200
        params = {"project": "synthetic-alpha"}
        response = client.get(JOBS, params=params)
        assert response.status_code == 200, response.text
        assert response.json()["active"] == 1
        assert [row["id"] for row in response.json()["items"]] == [str(job_ids[0])]
        assert "fixture_marker" not in response.text
        for identity in job_ids[1:]:
            assert client.get(JOBS, params={**params, "identity": identity}).json()["items"] == []
            assert client.get(SEARCH, params={**params, "q": identity}).json() == []
        hits = client.get(SEARCH, params={**params, "q": job_ids[0]}).json()
        assert [(hit["kind"], hit["identity"]) for hit in hits] == [("job", str(job_ids[0]))]
        assert client.get(JOBS, params={"project": "synthetic-beta", "limit": 0}).json() == {
            "active": 0,
            "items": [],
        }
        detailed = client.get(f"/api/v1/jobs/{job_ids[0]}", params=params)
        assert detailed.status_code == 200, detailed.text
        job = detailed.json()["job"]
        assert job["source"] == "analysis"
        assert job["status"] == "queued" and job["attempts"] == 0
        assert job["lease_state"] is None and job["started_at"] is None
        assert "fixture_marker" not in detailed.text
        assert "lease_token" not in detailed.text
        assert client.get(f"/api/v1/jobs/{job_ids[1]}", params=params).status_code == 404
        assert client.get(f"/api/v1/jobs/{job_ids[2]}", params=params).status_code == 404
        assert (
            client.get("/api/v1/jobs", params={**params, "status": "succeeded"}).json()["total"]
            == 0
        )
        assert client.get("/api/v1/jobs", params={**params, "limit": 1, "offset": 1}).json() == {
            "items": [],
            "total": 1,
        }
    database.engine.dispose()
