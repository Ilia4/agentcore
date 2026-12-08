from datetime import UTC, datetime

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.db.models import Agent, AuditLog
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.main import create_app

SYNTHETIC_PASSWORD = "synthetic-only fixture password"


def _admin(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/session",
        json={"username": "synthetic-admin", "password": SYNTHETIC_PASSWORD},
        headers={"X-AgentCore-Request": "1"},
    )
    assert response.status_code == 200
    return {"X-CSRF-Token": client.cookies["agentcore_csrf"]}


def _enroll(client: TestClient, headers: dict[str, str], project: str, runtime: str) -> dict:
    invitation = client.post(
        "/api/v1/admin/agent-invitations",
        json={"project_slug": project, "scopes": ["events:write"]},
        headers=headers,
    )
    assert invitation.status_code == 201, invitation.text
    response = client.post(
        "/api/v1/agents/enroll",
        json={
            "invitation_token": invitation.json()["token"],
            "name": f"synthetic-{runtime}",
            "runtime": runtime,
            "capabilities": [],
        },
    )
    assert response.status_code == 201, response.text
    assert (
        client.post(
            "/api/v1/agents/enroll",
            json={
                "invitation_token": invitation.json()["token"],
                "name": "duplicate",
                "runtime": runtime,
            },
        ).status_code
        == 403
    )
    return response.json()


def test_admin_enrollment_heartbeat_controls_and_limits(
    migrated_db: SecretStr, monkeypatch
) -> None:
    class SyntheticClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    monkeypatch.setattr("agentcore.gateway.limits.datetime", SyntheticClock)
    database = Database(migrated_db)
    bootstrap_admin(database, "synthetic-admin", SYNTHETIC_PASSWORD)
    database.engine.dispose()
    with TestClient(create_app(Settings(database_url=migrated_db))) as client:
        assert client.get("/api/v1/admin/agents").status_code == 401
        admin_headers = _admin(client)
        assert (
            client.post(
                "/api/v1/admin/agent-invitations",
                json={"project_slug": "alpha", "scopes": ["events:write"]},
            ).status_code
            == 403
        )
        hermes = _enroll(client, admin_headers, "alpha", "hermes")
        openclaw = _enroll(client, admin_headers, "beta", "openclaw")
        assert hermes["agent"]["id"] != openclaw["agent"]["id"]
        assert hermes["key"]["token"] != openclaw["key"]["token"]
        assert client.get("/api/v1/agents/me").status_code == 401
        bot_headers = {"Authorization": f"Bearer {hermes['key']['token']}"}
        profile = client.get("/api/v1/agents/me", headers=bot_headers)
        assert profile.status_code == 200 and profile.json()["project_slug"] == "alpha"
        assert profile.json()["last_heartbeat_at"] is None
        heartbeat = client.post("/api/v1/agents/heartbeat", json={}, headers=bot_headers)
        assert heartbeat.status_code == 200 and heartbeat.json()["last_heartbeat_at"] is not None
        assert (
            client.post(
                "/api/v1/agents/heartbeat", content="x" * 17000, headers=bot_headers
            ).status_code
            == 413
        )
        for _ in range(59):
            assert (
                client.post("/api/v1/agents/heartbeat", json={}, headers=bot_headers).status_code
                == 200
            )
        assert (
            client.post("/api/v1/agents/heartbeat", json={}, headers=bot_headers).status_code == 429
        )
        assert client.post("/api/v1/events", json={}, headers=bot_headers).status_code == 501
        page = client.get("/api/v1/admin/agents?project=alpha&limit=1&offset=0")
        assert page.status_code == 200 and page.json()["total"] == 1
        assert page.json()["items"][0]["id"] == hermes["agent"]["id"]
        assert client.get("/api/v1/admin/agents?limit=101").status_code == 422
        rotated = client.post(
            f"/api/v1/admin/agents/{hermes['agent']['id']}/keys/{hermes['key']['id']}/rotate",
            headers=admin_headers,
        )
        assert rotated.status_code == 200
        assert client.get("/api/v1/agents/me", headers=bot_headers).status_code == 401
        new_headers = {"Authorization": f"Bearer {rotated.json()['token']}"}
        assert client.get("/api/v1/agents/me", headers=new_headers).status_code == 200
        disabled = client.patch(
            f"/api/v1/admin/agents/{hermes['agent']['id']}/status",
            json={"status": "disabled"},
            headers=admin_headers,
        )
        assert disabled.status_code == 200
        assert client.get("/api/v1/agents/me", headers=new_headers).status_code == 401
        assert (
            client.patch(
                f"/api/v1/admin/agents/{hermes['agent']['id']}/status",
                json={"status": "active"},
                headers=admin_headers,
            ).status_code
            == 200
        )
        assert client.get("/api/v1/agents/me", headers=new_headers).status_code == 200
        assert (
            client.delete(
                f"/api/v1/admin/agents/{hermes['agent']['id']}/keys/{rotated.json()['id']}",
                headers=admin_headers,
            ).status_code
            == 204
        )
        assert client.get("/api/v1/agents/me", headers=new_headers).status_code == 401
        revoked = client.patch(
            f"/api/v1/admin/agents/{openclaw['agent']['id']}/status",
            json={"status": "revoked"},
            headers=admin_headers,
        )
        assert revoked.status_code == 200
        assert (
            client.get(
                "/api/v1/agents/me", headers={"Authorization": f"Bearer {openclaw['key']['token']}"}
            ).status_code
            == 401
        )
        assert (
            client.patch(
                f"/api/v1/admin/agents/{openclaw['agent']['id']}/status",
                json={"status": "active"},
                headers=admin_headers,
            ).status_code
            == 409
        )
    database = Database(migrated_db)
    with database.session() as db:
        assert len(db.scalars(select(Agent)).all()) == 2
        assert db.scalar(select(AuditLog.action).where(AuditLog.action == "agent.key_rotated"))
    database.engine.dispose()
