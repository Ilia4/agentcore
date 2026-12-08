from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import AuditLog, Event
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
