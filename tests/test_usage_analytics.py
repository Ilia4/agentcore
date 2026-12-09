from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll
from test_testing_storage import create_suite

from agentcore.analytics.usage import UsageRecord, usage_records
from agentcore.db.models import User


def send(client, headers, payload, *, event_type="model.usage", event_id=None, when=None):
    response = client.post(
        "/api/v1/events",
        headers=headers,
        json={
            "type": event_type,
            "schema_version": 1,
            "event_id": str(event_id or uuid4()),
            "occurred_at": when or datetime.now(UTC).isoformat(),
            "payload": payload,
        },
    )
    assert response.status_code in {200, 201}, response.text
    return response.json()


def records(database, project=None):
    with database.session() as db:
        owner = db.scalars(select(User.id)).one()
        rows = db.execute(select(usage_records(owner, project))).mappings()
        return [UsageRecord.model_validate(row) for row in rows]


def test_usage_projection_preserves_identity_grain_and_scope(catalog):
    client, database = catalog
    agent = enroll(client, "synthetic-cohort", ["events:write"])
    call = {
        "usage_source": "synthetic-hook",
        "usage_status": "actual",
        "provider": "fixture",
        "model": "fixture",
        "model_call_id": "fixture-call",
        "input_tokens": 9,
        "total_tokens": 9,
        "phase": "selection",
        "retry_count": 1,
        "call_status": "succeeded",
    }
    when = datetime.now(UTC).isoformat()
    send(client, agent, call, when=when)
    assert send(client, agent, call, when=when)["usage_duplicate"] is True
    send(
        client,
        agent,
        {
            "usage_source": "synthetic-counter",
            "usage_status": "actual",
            "session_id": "synthetic-session",
            "generation": 0,
            "snapshot_sequence": 1,
            "total_tokens": 20,
        },
        event_type="model.session_usage",
    )
    assert records(database, "unrelated-project") == []
    call_record, snapshot = sorted(records(database), key=lambda row: row.grain)
    assert call_record.grain == "model_call" and call_record.total_tokens == 9
    assert (call_record.purpose, call_record.retry_count, call_record.status) == (
        "tool_selection",
        1,
        "succeeded",
    )
    assert call_record.provenance == "synthetic" and call_record.output_tokens is None
    assert snapshot.overlap == "session_and_calls" and snapshot.task_id is None
    assert snapshot.grain == "session_snapshot" and snapshot.total_tokens == 20
    with database.session() as db:
        assert db.execute(select(usage_records(uuid4()))).all() == []
    send(client, agent, {**call, "usage_source": "another-hook"})
    assert [row.overlap for row in records(database) if row.grain == "model_call"] == [
        "call_identity"
    ] * 2


def test_bridge_usage_is_job_level_and_synthetic(catalog):
    client, database = catalog
    create_suite(client, database)
    rows = records(database, "synthetic-bridge")
    assert {row.role for row in rows} == {"builder", "reviewer", "tester"}
    assert all(
        row.grain == "ai_job" and row.model_call_id is None and row.session_id for row in rows
    )
    assert sum(row.total_tokens or 0 for row in rows) == 45
    assert all(row.provenance == "synthetic" and row.cost_amount is None for row in rows)
