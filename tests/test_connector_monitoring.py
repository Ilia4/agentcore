from uuid import uuid4

from fastapi.testclient import TestClient
from test_compute_api import compute as compute
from test_scripts_api import event

from agentcore.main import create_app


def test_monitoring_is_private_and_reports_only_available_information(compute):
    client, _, settings, _ = compute
    csrf = {"X-CSRF-Token": client.cookies["agentcore_csrf"]}
    invite = client.post(
        "/api/v1/admin/agent-invitations",
        headers=csrf,
        json={
            "project_slug": "synthetic-compute",
            "scopes": ["events:write"],
        },
    ).json()["token"]
    receipt = client.post(
        "/api/v1/agents/enroll",
        json={
            "invitation_token": invite,
            "name": "Synthetic monitoring",
            "runtime": "hermes",
            "runtime_version": "synthetic",
        },
    ).json()
    agent_id = receipt["agent"]["id"]
    key = receipt["key"]
    bearer = {"Authorization": f"Bearer {key['token']}"}
    path = f"/api/v1/admin/agents/{agent_id}/monitoring"
    with TestClient(create_app(settings)) as non_admin:
        assert non_admin.get(path, headers=bearer).status_code == 401
    assert client.get(path.replace(agent_id, str(uuid4()))).status_code == 404
    first = client.get(path).json()
    assert first["connector_version"] is None and first["telemetry_coverage"] is None
    assert first["collection_mode"] is None and first["key_status"] == "active"
    assert first["scopes"] == ["events:write"]
    assert client.post("/api/v1/agents/heartbeat", headers=bearer).status_code == 200
    metadata = {
        "connector_version": "0.1.0",
        "collection_mode": "manual",
        "telemetry_enabled": True,
    }
    assert client.post("/api/v1/agents/heartbeat", headers=bearer, json=metadata).status_code == 200
    assert (
        client.post(
            "/api/v1/agents/heartbeat", headers=bearer, json={**metadata, "unexpected": True}
        ).status_code
        == 422
    )
    error = event("connector.error", {"code": "api_unavailable"})
    assert client.post("/api/v1/events", headers=bearer, json=error).status_code == 201
    usage = event(
        "model.usage",
        {
            "model_call_id": "synthetic-call",
            "provider": "synthetic",
            "model": "synthetic",
            "usage_source": "synthetic",
            "usage_status": "unknown",
            "total_tokens": None,
        },
    )
    for status in (201, 200):
        assert client.post("/api/v1/events", headers=bearer, json=usage).status_code == status
    observed = client.get(path).json()
    assert observed["reported_at"] and observed["last_event_at"]
    assert observed["collection_mode"] == "manual" and observed["connector_version"] == "0.1.0"
    assert observed["telemetry_enabled"] is True and observed["telemetry_coverage"] is None
    assert observed["known_calls"] == 0 and observed["observed_calls"] == 1
    assert observed["last_connection_error"] == "api_unavailable"
    assert observed["scripts_accepted"] == observed["confirmed_executions"] == 0
    assert (
        client.post(
            "/api/v1/agents/heartbeat",
            headers=bearer,
            json={
                **metadata,
                "collection_mode": "disabled",
                "telemetry_enabled": False,
            },
        ).status_code
        == 200
    )
    assert (
        client.delete(f"/api/v1/admin/agents/{agent_id}/keys/{key['id']}", headers=csrf).status_code
        == 204
    )
    revoked = client.get(path).json()
    assert revoked["collection_mode"] == "disabled" and revoked["telemetry_enabled"] is False
    assert revoked["key_status"] == "revoked" and revoked["scopes"] == []
    assert key["token"] not in str(revoked)
