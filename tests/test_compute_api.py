from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_scripts_api import enroll

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.main import create_app
from agentcore.registry.seed import fixture_packages, seed_catalog

ROOT = Path(__file__).resolve().parents[1] / "tools" / "fixtures"
PROJECT = "synthetic-compute"


@pytest.fixture
def compute(migrated_db):
    settings = Settings(
        database_url=migrated_db,
        registry_fixture_mode=True,
        execution_mode="trusted_fixture",
        environment="test",
    )
    db = Database(migrated_db)
    bootstrap_admin(db, "synthetic-admin", "synthetic fixture only")
    packages = fixture_packages(ROOT)
    seed_catalog(settings, "synthetic-admin", PROJECT, packages)
    with TestClient(create_app(settings)) as client:
        assert (
            client.post(
                "/api/v1/auth/session",
                headers={"X-AgentCore-Request": "1"},
                json={
                    "username": "synthetic-admin",
                    "password": "synthetic fixture only",
                },
            ).status_code
            == 200
        )
        yield client, db, settings, packages
    db.engine.dispose()


def request_for(package):
    return {
        "task_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "expected_digest": package.digest,
        "parameters": package.manifest.examples[0].input,
    }


def path_for(package):
    return f"/api/v1/tools/{package.manifest.tool_id}/versions/{package.manifest.version}/execute"


def test_execution_contract_scope_idempotency_history_and_cancel(compute):
    client, _, _, packages = compute
    package = packages[0]
    bearer = enroll(client, PROJECT, ["tools:execute"])
    search_only = enroll(client, PROJECT, ["tools:search"])
    outsider = enroll(client, "synthetic-elsewhere", ["tools:execute"])
    peer = enroll(client, PROJECT, ["tools:execute"])
    path, data = path_for(package), request_for(package)
    assert client.post(path, headers=search_only, json=data).status_code == 403
    assert client.post(path, headers=outsider, json=data).status_code == 404
    assert (
        client.post(path.replace("/1.0.0/", "/9.0.0/"), headers=bearer, json=data).status_code
        == 404
    )
    assert (
        client.post(path, headers=bearer, json={**data, "expected_digest": "0" * 64}).status_code
        == 409
    )
    assert client.post(path, headers=bearer, json={**data, "parameters": {}}).status_code == 422
    response = client.post(path, headers=bearer, json=data)
    assert response.status_code == 202, response.text
    received = response.json()
    assert received["package_digest"] == package.digest and received["status"] == "queued"
    assert received["result"] is None and received["cpu_ms"] is None
    target = "/api/v1/executions/" + received["execution_id"]
    assert client.get(target, headers=outsider).status_code == 404
    assert client.get(target, headers=peer).status_code == 404
    replay = client.post(path, headers=bearer, json=data)
    assert replay.status_code == 200 and replay.json()["execution_id"] == received["execution_id"]
    changed = {**data, "parameters": {**data["parameters"], "round_digits": 3}}
    assert client.post(path, headers=bearer, json=changed).status_code == 409
    history = client.get("/api/v1/executions?status=queued&limit=1", headers=bearer).json()
    assert history["total"] == 1 and history["items"][0]["execution_id"] == received["execution_id"]
    assert client.post(target + "/cancel", headers=bearer).json()["status"] == "cancelled"
    assert client.post(target + "/cancel", headers=bearer).json()["error"]["code"] == "cancelled"


def test_ui_csrf_and_disabled_execution_mode(compute):
    client, _, settings, packages = compute
    package = packages[0]
    path, data = path_for(package), request_for(package)
    assert client.post(path, json=data).status_code == 403
    csrf = {"X-CSRF-Token": client.cookies["agentcore_csrf"]}
    assert client.post(path, headers=csrf, json=data).json()["source"] == "playground"
    bearer = enroll(client, PROJECT, ["tools:execute"])
    with TestClient(
        create_app(settings.model_copy(update={"execution_mode": "isolated"}))
    ) as blocked:
        denied = blocked.post(path, headers=bearer, json=data)
        assert denied.status_code == 503 and denied.json()["code"] == "sandbox_unavailable"
