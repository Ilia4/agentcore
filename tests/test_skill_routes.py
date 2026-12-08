from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_scripts_api import enroll
from test_skill_packages import sample_files

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import AuditLog
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.identity.models import User
from agentcore.main import create_app
from agentcore.registry import lifecycle
from agentcore.registry.packages import check_package, create_version, package_digest

PASSWORD = "synthetic-only fixture password"


@pytest.fixture
def registry(migrated_db):
    settings = Settings(database_url=migrated_db, registry_fixture_mode=True, environment="test")
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-admin", PASSWORD)
    with database.session() as db:
        owner = db.scalar(select(User.id))
    with TestClient(create_app(settings)) as client:
        assert (
            client.post(
                "/api/v1/auth/session",
                headers={"X-AgentCore-Request": "1"},
                json={
                    "username": "synthetic-admin",
                    "password": PASSWORD,
                },
            ).status_code
            == 200
        )
        yield client, database, owner, settings
    database.engine.dispose()


def seed(registry, monkeypatch, project="synthetic-alpha", **fields):
    _, database, owner, settings = registry
    package = check_package(sample_files(**fields))
    monkeypatch.setattr(
        lifecycle,
        "TRUSTED_PACKAGES",
        lifecycle.TRUSTED_PACKAGES
        | {
            (package.manifest.tool_id, package.manifest.version, package.digest),
        },
    )
    with database.session.begin() as db:
        skill, version = create_version(db, owner, project, package, trusted_fixture=True)
        lifecycle.activate_fixture(db, settings, skill, version)
    return skill.id


def test_draft_does_not_open_publication_and_owner_can_review(registry):
    client, database, owner, settings = registry
    files = sample_files()
    body = {"files": files, "digest": package_digest(files), "project": "synthetic-alpha"}
    csrf = {"X-CSRF-Token": client.cookies["agentcore_csrf"]}
    url = "/api/v1/admin/tools/drafts"
    assert client.post(url, json=body).status_code == 403
    assert (
        client.post(url, json={**body, "project": "normal-project"}, headers=csrf).status_code
        == 403
    )
    assert client.post(url, json={**body, "digest": "a" * 64}, headers=csrf).status_code == 422
    created = client.post(url, json=body, headers=csrf)
    assert created.status_code == 201
    tool_id = created.json()["id"]
    assert created.json()["status"] == "draft"
    assert client.post(url, json=body, headers=csrf).status_code == 409
    assert (
        client.get(f"/api/v1/tools/{tool_id}/versions/1.0.0/source").json()["text"]
        == files["main.py"]
    )
    assert (
        client.get(f"/api/v1/tools/{tool_id}/versions/1.0.0/documentation").json()["text"]
        == files["README.md"]
    )
    assert client.get(f"/api/v1/tools/{tool_id}/versions/1.0.0/tests").json()["result"] is None
    bearer = enroll(client, "synthetic-alpha", ["tools:search"])
    assert client.get(f"/api/v1/tools/{tool_id}", headers=bearer).status_code == 404
    assert client.get("/api/v1/tools", headers=bearer).json()["total"] == 0
    assert client.post(f"/api/v1/admin/tools/{tool_id}/publish", headers=csrf).status_code == 404
    with database.session() as db:
        skill = lifecycle.lock_owned_tool(db, owner, UUID(tool_id))
        version = lifecycle.exact_version(db, skill, "1.0.0")
        with pytest.raises(ApiError, match="publication_blocked"):
            lifecycle.activate_fixture(db, settings, skill, version)


def test_scoped_exact_version_history_and_transitions(registry, monkeypatch):
    client, database, _, settings = registry
    tool_id = seed(registry, monkeypatch, version="1.0.0")
    assert seed(registry, monkeypatch, version="2.0.0") == tool_id
    csrf = {"X-CSRF-Token": client.cookies["agentcore_csrf"]}
    bearer = enroll(client, "synthetic-alpha", ["tools:search"])
    other = enroll(client, "synthetic-beta", ["tools:search"])
    denied = enroll(client, "synthetic-alpha", ["events:write"])
    path = "/api/v1/tools/synthetic_count"
    assert client.get(path, headers=denied).status_code == 403
    assert client.get(path, headers=other).status_code == 404
    assert client.get(path, headers=bearer).json()["version"] == "2.0.0"
    assert client.get(path + "/versions/1.0.0", headers=bearer).status_code == 404
    assert client.get(path + "/versions/2.0.0/source", headers=bearer).status_code == 403
    assert client.get(path + "/versions/2.0.0/documentation", headers=bearer).status_code == 200
    with TestClient(create_app(settings.model_copy(update={"environment": "production"}))) as prod:
        assert prod.get(path, headers=bearer).status_code == 404
    admin = f"/api/v1/admin/tools/{tool_id}"
    target = {"version": "1.0.0"}
    assert client.post(admin + "/rollback", json=target).status_code == 403
    assert client.post(admin + "/versions/2.0.0/deprecate", headers=csrf).status_code == 204
    assert client.get(path, headers=bearer).status_code == 404
    assert client.post(admin + "/rollback", headers=csrf, json=target).status_code == 204
    assert client.get(path, headers=bearer).json()["version"] == "1.0.0"
    assert client.post(admin + "/versions/2.0.0/revoke", headers=csrf).status_code == 204
    assert client.get(path + "/versions", headers=bearer).json()["total"] == 1
    assert client.get(path + "/versions").json()["total"] == 2
    assert client.post(admin + "/disable", headers=csrf).status_code == 204
    assert client.get(path, headers=bearer).status_code == 404
    result = client.get("/api/v1/tools", params={"q": "строк", "status": "disabled", "limit": 1})
    assert result.json()["total"] == 1
    assert result.json()["items"][0]["call_count"] is None
    with database.session() as db:
        actions = set(db.scalars(select(AuditLog.action)))
        assert {
            "registry.rolled_back",
            "registry.disabled",
            "registry.revoked",
            "registry.deprecated",
        } <= actions
