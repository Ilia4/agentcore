from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import Script, ScriptRun
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.main import create_app

PASSWORD = "synthetic-only fixture password"


def enroll(client, project, scopes):
    invitation = client.post(
        "/api/v1/admin/agent-invitations",
        json={"project_slug": project, "scopes": scopes},
        headers={"X-CSRF-Token": client.cookies["agentcore_csrf"]},
    ).json()
    response = client.post(
        "/api/v1/agents/enroll",
        json={
            "invitation_token": invitation["token"],
            "name": project,
            "runtime": "hermes",
        },
    )
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json()["key"]["token"]}


@pytest.fixture
def catalog(migrated_db):
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-admin", PASSWORD)
    with TestClient(create_app(Settings(database_url=migrated_db))) as client:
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
        yield client, database
    database.engine.dispose()


def submission(code="print(1)"):
    return {
        "client_submission_id": str(uuid4()),
        "name": "Synthetic test",
        "description": "Count rows",
        "language": "python",
        "code": code,
        "sha256": sha256(code.encode()).hexdigest(),
        "source": "manual",
        "permission": "owner_approved",
        "provenance_ref": str(uuid4()),
    }


def event(kind, payload, **kw):
    return {
        "schema_version": 1,
        "event_id": str(uuid4()),
        "type": kind,
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
        **kw,
    }


def test_collector_scope_content_and_concurrent_dedup(catalog):
    client, _ = catalog
    first = enroll(client, "synthetic-alpha", ["scripts:submit", "events:write"])
    second = enroll(client, "synthetic-beta", ["scripts:submit", "events:write"])
    denied = enroll(client, "synthetic-gamma", ["events:write"])
    data = submission()
    path = "/api/v1/scripts"
    assert client.post(path, headers=denied, json=data).status_code == 403
    assert client.post(path, headers=first, content=b"raw").status_code == 415
    assert (
        client.post(
            path, headers={**first, "Content-Type": "application/json"}, content=b"\xff"
        ).status_code
        == 422
    )
    assert client.post(path, headers=first, json=submission("#" + "я" * 9000)).status_code == 413
    assert client.post(path, headers=first, json=submission("#" + "x" * 17000)).status_code == 413
    assert client.post(path, headers=first, json={**data, "sha256": "a" * 64}).status_code == 422
    barrier = Barrier(2, timeout=10)

    def send(_):
        barrier.wait()
        return client.post(path, headers=first, json=data)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, range(2)))
    assert sorted(result.status_code for result in results) == [200, 201]
    script_id = results[0].json()["id"]
    assert {result.json()["id"] for result in results} == {script_id}
    assert client.post(path, headers=first, json=submission()).json()["id"] == script_id
    assert client.post(path, headers=first, json={**data, "name": "Changed"}).status_code == 409
    assert client.get(path + "/" + script_id, headers=second).status_code == 404
    assert client.get(path + "/" + script_id + "/runs", headers=second).status_code == 404
    assert client.get(path, headers=second).json()["total"] == 0
    assert client.post(path, headers=second, json=data).status_code == 201
    assert client.get(path, headers=second).json()["items"][0]["id"] != script_id
    assert client.get(path + "/" + script_id, headers=first).json()["code"] == data["code"]


def test_script_event_link_and_usage_dedup(catalog):
    client, database = catalog
    owner = enroll(client, "synthetic-alpha", ["scripts:submit", "events:write"])
    other = enroll(client, "synthetic-beta", ["scripts:submit", "events:write"])
    data = submission()
    script = client.post("/api/v1/scripts", headers=owner, json=data).json()
    payload = {
        "status": "succeeded",
        "source": "wrapper",
        "language": "python",
        "script_ref": script["id"],
        "sha256": data["sha256"],
    }
    task = str(uuid4())
    events = "/api/v1/events"
    assert (
        client.post(events, headers=other, json=event("script.completed", payload)).status_code
        == 404
    )
    wrong = event("script.completed", {**payload, "sha256": "a" * 64})
    assert client.post(events, headers=owner, json=wrong).status_code == 422
    completion = event("script.completed", payload, task_id=task)
    assert client.post(events, headers=owner, json=completion).status_code == 422
    started = event("task.started", {"source": "wrapper"}, task_id=task)
    assert client.post(events, headers=owner, json=started).status_code == 201
    assert client.post(events, headers=owner, json=completion).status_code == 201
    assert client.post(events, headers=owner, json=completion).status_code == 200
    usage = event(
        "model.usage",
        {
            "model_call_id": "synthetic-call",
            "provider": "synthetic",
            "model": "synthetic",
            "usage_source": "synthetic",
            "usage_status": "actual",
            "total_tokens": 9,
        },
        task_id=task,
    )
    assert client.post(events, headers=owner, json=usage).status_code == 201
    linked = {**payload, "model_call_id": "synthetic-call", "usage_source": "synthetic"}
    assert (
        client.post(
            events, headers=owner, json=event("script.completed", linked, task_id=task)
        ).status_code
        == 201
    )
    assert (
        client.post(
            events, headers=owner, json=event("script.completed", linked, task_id=task)
        ).status_code
        == 409
    )
    filters = {
        "q": "count rows",
        "project": "synthetic-alpha",
        "source": "manual",
        "agent_id": script["agent_id"],
        "language": "python",
        "status": "passed",
        "sort": "runs",
        "limit": 1,
    }
    filtered = client.get("/api/v1/scripts", params=filters, headers=owner).json()
    assert filtered["total"] == 1 and filtered["total_runs"] == 2
    assert filtered["items"][0]["run_count"] == 2
    status_filter = {**filters, "execution_status": "succeeded"}
    assert client.get("/api/v1/scripts", params=status_filter, headers=owner).json()["total"] == 1
    status_filter["execution_status"] = "none"
    assert client.get("/api/v1/scripts", params=status_filter, headers=owner).json()["total"] == 0
    assert (
        client.get(
            "/api/v1/scripts", params={**filters, "project": "synthetic-beta"}, headers=owner
        ).json()["items"]
        == []
    )
    assert (
        client.get("/api/v1/scripts", params={**filters, "offset": 1}, headers=owner).json()[
            "items"
        ]
        == []
    )
    run_list = client.get(f"/api/v1/scripts/{script['id']}/runs", headers=owner).json()
    assert run_list["total"] == 2
    assert {run["total_tokens"] for run in run_list["items"]} == {None, 9}
    with database.session() as db:
        runs = list(db.scalars(select(ScriptRun)))
        assert len(runs) == 2
        assert {str(run.task_id) for run in runs} == {task}
        assert sum(run.model_call_row_id is not None for run in runs) == 1
        assert all(run.result_status == "unverified" for run in runs)


@pytest.mark.parametrize(
    ("code", "description"),
    [
        ('apiKey = "fixture-value"', "Rows"),
        ('options = {"credential": "fixture-value"}', "Rows"),
        ('def run(password="fixture-value"): ...', "Rows"),
        ('connect(dsn="fixture-value")', "Rows"),
        ('address = "synthetic street"', "Rows"),
        ('path = "/srv/private-fixture/data.csv"', "Rows"),
        ('url = "postgresql://sample:fixture@localhost/database"', "Rows"),
        ('message = "-----BEGIN " + "PRIVATE KEY-----"', "Rows"),
        ("# password = fixture-value\nx = 1", "Rows"),
        ("x = 1", "Contact sample@example.invalid"),
    ],
)
def test_sanitation_rejects_without_retaining_content(catalog, capsys, code, description):
    client, database = catalog
    headers = enroll(client, "synthetic-alpha", ["scripts:submit"])
    result = client.post(
        "/api/v1/scripts",
        headers=headers,
        json={
            **submission(code),
            "description": description,
        },
    )
    assert result.status_code == 422
    assert result.json()["code"] == "sanitation_rejected"
    assert code not in result.text and "fixture-value" not in result.text
    assert "fixture-value" not in capsys.readouterr().err
    with database.session() as db:
        assert db.scalar(select(Script.id)) is None
