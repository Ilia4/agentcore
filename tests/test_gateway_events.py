from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import AuditLog, Event, ModelCall, SessionUsageSnapshot
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.main import create_app

SYNTHETIC_PASSWORD = "synthetic-only fixture password"


def _client_credentials(client: TestClient, project: str) -> tuple[str, str]:
    assert (
        client.post(
            "/api/v1/auth/session",
            json={"username": "synthetic-admin", "password": SYNTHETIC_PASSWORD},
            headers={"X-AgentCore-Request": "1"},
        ).status_code
        == 200
    )
    invitation = client.post(
        "/api/v1/admin/agent-invitations",
        json={"project_slug": project, "scopes": ["events:write"]},
        headers={"X-CSRF-Token": client.cookies["agentcore_csrf"]},
    )
    assert invitation.status_code == 201
    enrollment = client.post(
        "/api/v1/agents/enroll",
        json={
            "invitation_token": invitation.json()["token"],
            "name": "synthetic",
            "runtime": "hermes",
        },
    )
    assert enrollment.status_code == 201
    return enrollment.json()["agent"]["id"], enrollment.json()["key"]["token"]


def test_versioned_event_idempotency_project_and_redaction(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-admin", SYNTHETIC_PASSWORD)
    database.engine.dispose()

    with TestClient(create_app(Settings(database_url=migrated_db))) as client:
        agent_a, key_a = _client_credentials(client, "alpha")
        agent_b, key_b = _client_credentials(client, "beta")
        event = {
            "schema_version": 1,
            "event_id": str(uuid4()),
            "task_id": str(uuid4()),
            "type": "task.started",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {"source": "manual"},
        }
        first = client.post(
            "/api/v1/events", json=event, headers={"Authorization": f"Bearer {key_a}"}
        )
        assert first.status_code == 201, first.text
        duplicate = client.post(
            "/api/v1/events", json=event, headers={"Authorization": f"Bearer {key_a}"}
        )
        assert duplicate.status_code == 200 and duplicate.json()["duplicate"]
        assert duplicate.json()["id"] == first.json()["id"]
        altered = {**event, "payload": {"source": "hook"}}
        assert (
            client.post(
                "/api/v1/events", json=altered, headers={"Authorization": f"Bearer {key_a}"}
            ).status_code
            == 409
        )
        # Event IDs are scoped to the authenticated instance.
        other = client.post(
            "/api/v1/events", json=event, headers={"Authorization": f"Bearer {key_b}"}
        )
        assert other.status_code == 201 and other.json()["id"] != first.json()["id"]
        assert (
            client.post(
                "/api/v1/events",
                json={**event, "agent_id": agent_b},
                headers={"Authorization": f"Bearer {key_a}"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/events",
                json={**event, "project_slug": "beta"},
                headers={"Authorization": f"Bearer {key_a}"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/events",
                json={**event, "payload": {"source": "manual", "prompt": "synthetic secret"}},
                headers={"Authorization": f"Bearer {key_a}"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/events",
                json={**event, "schema_version": 2},
                headers={"Authorization": f"Bearer {key_a}"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/events",
                json={**event, "occurred_at": (datetime.now(UTC) - timedelta(days=8)).isoformat()},
                headers={"Authorization": f"Bearer {key_a}"},
            ).status_code
            == 422
        )
    database = Database(migrated_db)
    with database.session() as db:
        rows = db.scalars(select(Event).order_by(Event.project_slug)).all()
        assert len(rows) == 2
        assert {row.project_slug for row in rows} == {"alpha", "beta"}
        assert {str(row.agent_id) for row in rows} == {agent_a, agent_b}
        assert all(row.payload == {"source": "manual"} for row in rows)
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "agent.event_accepted")
            )
            == 2
        )
    database.engine.dispose()


def test_usage_call_and_session_snapshot_separation(migrated_db: SecretStr) -> None:
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-admin", SYNTHETIC_PASSWORD)
    database.engine.dispose()
    with TestClient(create_app(Settings(database_url=migrated_db))) as client:
        _, hermes = _client_credentials(client, "alpha")
        _, openclaw = _client_credentials(client, "beta")
        occurred = datetime.now(UTC).isoformat()
        base = {
            "schema_version": 1,
            "occurred_at": occurred,
            "event_id": str(uuid4()),
            "task_id": str(uuid4()),
            "run_id": "synthetic-run-1",
        }
        usage = {
            **base,
            "type": "model.usage",
            "payload": {
                "model_call_id": "synthetic-call-1",
                "provider": "synthetic-provider",
                "model": "synthetic-model",
                "model_version": "v1",
                "usage_source": "synthetic.hermes.post_api_request",
                "usage_status": "actual",
                "input_tokens": 100,
                "output_tokens": 20,
                "total_tokens": 120,
                "cached_input_tokens": 30,
                "reasoning_tokens": 5,
                "cached_input_semantics": "included_in_input",
                "reasoning_semantics": "included_in_output",
                "duration_ms": 450,
            },
        }
        headers = {"Authorization": f"Bearer {hermes}"}
        first = client.post("/api/v1/events", json=usage, headers=headers)
        assert first.status_code == 201, first.text
        assert first.json()["usage_duplicate"] is False
        same = client.post("/api/v1/events", json=usage, headers=headers)
        assert same.status_code == 200 and same.json()["usage_duplicate"] is True
        new_receipt = client.post(
            "/api/v1/events", json={**usage, "event_id": str(uuid4())}, headers=headers
        )
        assert new_receipt.status_code == 201 and new_receipt.json()["usage_duplicate"] is True
        changed = {
            **usage,
            "event_id": str(uuid4()),
            "payload": {**usage["payload"], "input_tokens": 101},
        }
        assert client.post("/api/v1/events", json=changed, headers=headers).status_code == 409
        # A separate agent can use the same source and native call ID.
        assert (
            client.post(
                "/api/v1/events", json=usage, headers={"Authorization": f"Bearer {openclaw}"}
            ).status_code
            == 201
        )
        unknown = {
            **base,
            "event_id": str(uuid4()),
            "type": "model.usage",
            "payload": {
                "model_call_id": "synthetic-call-unknown",
                "provider": "synthetic-provider",
                "model": "synthetic-model",
                "usage_source": "synthetic.hermes.post_api_request",
                "usage_status": "unknown",
            },
        }
        assert client.post("/api/v1/events", json=unknown, headers=headers).status_code == 201
        invalid_unknown = {
            **unknown,
            "event_id": str(uuid4()),
            "payload": {**unknown["payload"], "input_tokens": 0},
        }
        assert (
            client.post("/api/v1/events", json=invalid_unknown, headers=headers).status_code == 422
        )
        estimated = {
            **base,
            "event_id": str(uuid4()),
            "type": "model.usage",
            "payload": {
                **unknown["payload"],
                "model_call_id": "synthetic-call-estimated",
                "usage_status": "estimated",
                "total_tokens": 7,
                "cost_status": "estimated",
                "cost_amount": "0.012345",
                "currency": "USD",
            },
        }
        assert client.post("/api/v1/events", json=estimated, headers=headers).status_code == 201
        invalid_cost = {
            **estimated,
            "event_id": str(uuid4()),
            "payload": {**estimated["payload"], "currency": None},
        }
        assert client.post("/api/v1/events", json=invalid_cost, headers=headers).status_code == 422
        snapshot_payload = {
            "session_id": "synthetic-session",
            "generation": 0,
            "snapshot_sequence": 1,
            "usage_source": "synthetic.openclaw.session",
            "usage_status": "actual",
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
        }
        snapshot = {
            **base,
            "event_id": str(uuid4()),
            "type": "model.session_usage",
            "task_id": None,
            "payload": snapshot_payload,
        }
        assert client.post("/api/v1/events", json=snapshot, headers=headers).status_code == 201
        assert (
            client.post(
                "/api/v1/events", json={**snapshot, "event_id": str(uuid4())}, headers=headers
            ).json()["usage_duplicate"]
            is True
        )
        snapshot_next = {
            **snapshot,
            "event_id": str(uuid4()),
            "payload": {
                **snapshot_payload,
                "snapshot_sequence": 2,
                "input_tokens": 150,
                "total_tokens": 170,
            },
        }
        assert client.post("/api/v1/events", json=snapshot_next, headers=headers).status_code == 201
    database = Database(migrated_db)
    with database.session() as db:
        calls = db.scalars(select(ModelCall).order_by(ModelCall.model_call_id)).all()
        snapshots = db.scalars(select(SessionUsageSnapshot)).all()
        assert len(calls) == 4
        assert len(snapshots) == 2
        unknown_call = next(
            call for call in calls if call.model_call_id == "synthetic-call-unknown"
        )
        assert unknown_call.input_tokens is None and unknown_call.total_tokens is None
        assert sum(call.total_tokens or 0 for call in calls if call.project_slug == "alpha") == 127
        estimated_call = next(
            call for call in calls if call.model_call_id == "synthetic-call-estimated"
        )
        assert estimated_call.cost_amount == Decimal("0.012345")
        assert estimated_call.currency == "USD"
        assert {snapshot.snapshot_sequence for snapshot in snapshots} == {1, 2}
        assert all(snapshot.task_id is None for snapshot in snapshots)
    database.engine.dispose()
