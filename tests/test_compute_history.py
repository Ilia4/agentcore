from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from test_compute_api import PROJECT, path_for, request_for
from test_compute_api import compute as compute
from test_scripts_api import enroll, event

from agentcore.compute.models import ToolExecution
from agentcore.compute.retention import purge_execution_payloads
from agentcore.gateway.usage_models import ModelCall
from agentcore.jobs.worker import run_one


def test_history_counts_only_measured_runs_and_links_matching_usage(compute):
    client, database, settings, packages = compute
    package = packages[0]
    user = enroll(client, PROJECT, ["tools:execute", "events:write"])
    peer = enroll(client, PROJECT, ["events:write"])
    body = request_for(package)
    tool = f"/api/v1/tools/{package.manifest.tool_id}"
    events = "/api/v1/events"
    request = client.post(path_for(package), headers=user, json=body)
    assert request.status_code == 202
    detail = request.headers["Location"]
    for actor in (user, peer):
        started = event("task.started", {"source": "wrapper"}, task_id=body["task_id"])
        assert client.post(events, headers=actor, json=started).status_code == 201
        usage = event(
            "model.usage",
            {
                "model_call_id": "synthetic-only",
                "provider": "synthetic",
                "model": "synthetic",
                "usage_source": "synthetic",
                "usage_status": "unknown",
            },
            task_id=body["task_id"],
        )
        assert client.post(events, headers=actor, json=usage).status_code == 201
    reported = event(
        "tool.executed",
        {"tool_id": package.manifest.tool_id, "version": "1.0.0", "status": "succeeded"},
        task_id=body["task_id"],
    )
    assert client.post(events, headers=user, json=reported).status_code == 201
    assert client.get(tool).json()["call_count"] is None
    assert run_one(database, settings)
    execution = client.get(detail, headers=user).json()
    assert execution["duration_ms"] >= 0 and execution["cpu_ms"] >= 0
    assert execution["peak_memory_bytes"] is None
    assert execution["queue_wait_ms"] >= 0 and execution["total_duration_ms"] >= 0
    with database.session() as db:
        calls = db.scalars(select(ModelCall)).all()
        [matching] = [str(call.id) for call in calls if str(call.agent_id) == execution["agent_id"]]
    assert execution["related_model_call_ids"] == [matching]
    assert client.get(tool).json()["call_count"] == 1
    assert client.post(path_for(package), headers=user, json=body).status_code == 200
    assert client.get(tool).json()["call_count"] == 1


def test_retention_hides_then_purges_payload_and_preserves_receipt(compute):
    client, database, settings, packages = compute
    user = enroll(client, PROJECT, ["tools:execute"])
    package = packages[0]
    path, body = path_for(package), request_for(package)
    response = client.post(path, headers=user, json=body)
    identifier = UUID(response.json()["execution_id"])
    detail = response.headers["Location"]
    assert run_one(database, settings)
    assert client.get(detail, headers=user).json()["result"] is not None
    with database.session.begin() as db:
        db.execute(
            update(ToolExecution)
            .where(ToolExecution.id == identifier)
            .values(payload_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    expired = client.get(detail, headers=user).json()
    assert expired["payload_expired"] and expired["result"] is None
    with database.session.begin() as db:
        assert purge_execution_payloads(db, 100) == 1
        assert purge_execution_payloads(db, 100) == 0
        record = db.get_one(ToolExecution, identifier)
        assert record.parameters is None and record.result is None
    repeat = client.post(path, headers=user, json=body)
    assert repeat.status_code == 200
    assert repeat.json() == expired
