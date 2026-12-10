import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.evaluation_benchmarks import packs

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.identity.models import User
from agentcore.identity.passwords import password_hasher
from agentcore.main import create_app
from agentcore.registry.manifest import validate_payload

API = "/api/v1/evaluation"
PASSWORD = "synthetic-only benchmark passphrase"


def authenticate(client, username):
    response = client.post(
        "/api/v1/auth/session",
        headers={"X-AgentCore-Request": "1"},
        json={"username": username, "password": PASSWORD},
    )
    assert response.status_code == 200
    return {"X-CSRF-Token": client.cookies["agentcore_csrf"]}


def test_synthetic_packs_keep_independent_families_and_use_actual_manifests():
    root = Path(__file__).resolve().parents[1] / "tools" / "fixtures"
    development, holdout, uncovered = packs()
    assert [len(suite.tasks) for suite in (development, holdout, uncovered)] == [12, 24, 6]
    assert {task.family for task in development.tasks}.isdisjoint(
        task.family for task in holdout.tasks
    )
    assert {task.category for task in holdout.tasks} == {"aggregation", "comparison", "join"}
    for task in development.tasks + holdout.tasks:
        assert task.coverage is not None
        schema = json.loads((root / task.coverage / "manifest.json").read_text(encoding="utf8"))
        validate_payload(schema["input_schema"], task.input)
        if task.assertion.comparison == "exact":
            validate_payload(schema["output_schema"], task.assertion.expected)
    assert all(task.coverage is None for task in uncovered.tasks)


def test_benchmark_versions_are_scoped_and_oracles_are_private(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-benchmark-owner", PASSWORD)
    with database.session.begin() as db:
        db.add_all(
            [
                User(
                    username=username, password_hash=password_hasher.hash(PASSWORD), role_name=role
                )
                for username, role in [
                    ("synthetic-benchmark-other", "admin"),
                    ("synthetic-benchmark-viewer", "viewer"),
                ]
            ]
        )
    with database.session() as db:
        owner_id = db.scalar(select(User.id).where(User.username == "synthetic-benchmark-owner"))
    app = create_app(Settings(database_url=migrated_db))
    with TestClient(app) as owner, TestClient(app) as other, TestClient(app) as viewer:
        assert owner.get(API + "/suites").status_code == 401
        headers = authenticate(owner, "synthetic-benchmark-owner")
        authenticate(other, "synthetic-benchmark-other")
        viewer_headers = authenticate(viewer, "synthetic-benchmark-viewer")
        payload = packs()[1].model_dump(mode="json")
        payload["project_slug"] = "synthetic-evaluation"
        assert owner.post(API + "/suites", json=payload).status_code == 403
        assert viewer.post(API + "/suites", json=payload, headers=viewer_headers).status_code == 403
        result = owner.post(API + "/suites", json=payload, headers=headers)
        assert result.status_code == 201, result.text
        original = result.json()
        assert original["owner_id"] == str(owner_id) and original["status"] == "draft"
        identity = original["id"]
        base = f"{API}/suites/{identity}"
        assert owner.post(API + "/suites", json=payload, headers=headers).json()["id"] == identity
        assert other.get(base).status_code == 404
        assert other.get(API + "/suites").json() == {"items": [], "total": 0}
        assert (
            owner.get(API + "/suites", params={"project": "synthetic-other"}).json()["total"] == 0
        )
        assert owner.post(base + "/freeze", headers=headers).json()["status"] == "frozen"
        task = owner.get(API + "/tasks", params={"suite": identity}).json()[0]
        url = f"{API}/tasks/{task['id']}"
        detail = owner.get(url).json()
        assert {"prompt", "input", "input_digest"} <= detail.keys()
        assert {"assertion", "oracle_note", "expected"}.isdisjoint(detail)
        assert other.get(url).status_code == 404
        with TestClient(app) as agent:
            assert (
                agent.get(url, headers={"Authorization": "Bearer synthetic-agent"}).status_code
                == 401
            )
        assert (
            viewer.get(url, headers={"Authorization": "Bearer synthetic-agent"}).status_code == 403
        )
        payload.pop("project_slug")
        payload["tasks"][0]["prompt"] = "Изменённая контрольная задача."
        new = owner.post(base + "/revisions", json=payload, headers=headers).json()
        assert new["version"] == 2 and new["digest"] != original["digest"]
        assert (
            owner.post(base + "/revisions", json=payload, headers=headers).json()["id"] == new["id"]
        )
        assert owner.get(base).json()["status"] == "frozen"
        assert owner.post(base + "/archive", headers=headers).json()["status"] == "archived"
        assert owner.post(base + "/freeze", headers=headers).status_code == 409
    database.engine.dispose()
