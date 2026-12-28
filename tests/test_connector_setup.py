from hashlib import sha256

from connector.common.package import verify_archive
from connector.distribution import build
from fastapi.testclient import TestClient
from test_compute_api import compute as compute

from agentcore.main import create_app

PATH = "/api/v1/admin/connector-setups"


def _client(settings, tmp_path):
    archive = tmp_path / "synthetic-connector.zip"
    bridge_archive = tmp_path / "synthetic-bridge.zip"
    build(archive)
    build(bridge_archive, bridge=True)
    configured = settings.model_copy(
        update={
            "connector_machine_origin": "https://agentcore.example.invalid",
            "connector_ca_sha256": "1" * 64,
            "connector_archive": archive,
            "ai_bridge_archive": bridge_archive,
        }
    )
    return TestClient(create_app(configured)), sha256(archive.read_bytes()).hexdigest()


def _csrf(client):
    result = client.post(
        "/api/v1/auth/session",
        headers={"X-AgentCore-Request": "1"},
        json={"username": "synthetic-admin", "password": "synthetic fixture only"},
    )
    assert result.status_code == 200
    return {"X-CSRF-Token": client.cookies["agentcore_csrf"]}


def _create(client, csrf):
    body = {"name": "Synthetic Hermes", "project_slug": "synthetic-onboarding"}
    response = client.post(PATH, headers=csrf, json=body)
    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def _enroll(client, invite, *, runtime="hermes", capability=True):
    return client.post(
        "/api/v1/agents/enroll",
        json={
            "invitation_token": invite,
            "name": "Synthetic Hermes",
            "runtime": runtime,
            "capabilities": ["agentcore-protocol:1", "agentcore-kind:connector"]
            if capability
            else [],
        },
    )


def test_setup_prompt_is_separate_and_only_observed_stages_are_recorded(compute, tmp_path):
    _, _, settings, _ = compute
    instance, digest = _client(settings, tmp_path)
    with instance as client:
        assert client.get(PATH + "/options").status_code == 401
        csrf = _csrf(client)
        receipt = _create(client, csrf)
        invite = receipt["invitation"]
        prompt = receipt["instructions"]
        assert "skills:submit" in prompt and "approval" in prompt
        assert invite not in prompt and digest in prompt and "1" * 64 in prompt
        assert all(
            term in prompt for term in ("--component client", "--component helper", "--socket")
        )
        assert (
            "https://agentcore.example.invalid/api/v1/connector/releases/0.3.1/connector" in prompt
        )
        path = f"{PATH}/{receipt['setup']['id']}"
        initial = client.get(path).json()
        assert not initial["connected"] and initial["package_downloaded_at"] is None
        assert _enroll(client, invite, runtime="openclaw").status_code == 403
        assert _enroll(client, invite, capability=False).status_code == 403
        enrolled = _enroll(client, invite)
        assert enrolled.status_code == 201
        assert _enroll(client, invite).status_code == 403
        data = enrolled.json()
        assert "token" not in client.get(path).json()
        assert not client.get(path).json()["connected"]
        bearer = {"Authorization": f"Bearer {data['key']['token']}"}
        assert client.post("/api/v1/agents/diagnostics", headers=bearer).status_code == 409
        heartbeat = client.post(
            "/api/v1/agents/heartbeat",
            headers=bearer,
            json={
                "connector_version": "0.3.1",
                "collection_mode": "disabled",
                "telemetry_enabled": False,
            },
        )
        assert heartbeat.status_code == 200
        diagnostic = client.post("/api/v1/agents/diagnostics", headers=bearer)
        assert diagnostic.json()["scopes"] == ["tools:search"]
        status = client.get(path).json()
        assert status["connected"] and status["diagnostics_completed_at"]
        assert status["package_downloaded_at"] is None
        assert client.delete(path, headers=csrf).status_code == 409
        key = f"/api/v1/admin/agents/{data['agent']['id']}/keys/{data['key']['id']}"
        assert client.delete(key, headers=csrf).status_code == 204
        assert not client.get(path).json()["connected"]


def test_setup_cancel_requires_owner_admin_and_blocks_enrollment(compute, tmp_path):
    _, _, settings, _ = compute
    instance, _ = _client(settings, tmp_path)
    with instance as client:
        csrf = _csrf(client)
        system = _create(client, csrf)
        path = f"{PATH}/{system['setup']['id']}"
        assert client.delete(path).status_code == 403
        assert client.delete(path, headers=csrf).status_code == 204
        assert client.delete(path, headers=csrf).status_code == 204
        assert client.get(path).json()["revoked_at"]
        assert _enroll(client, system["invitation"]).status_code == 403


def test_release_metadata_and_download_match_exact_packages(compute, tmp_path):
    _, _, settings, _ = compute
    instance, _ = _client(settings, tmp_path)
    metadata = "/api/v1/admin/connector-releases"
    machine = "/api/v1/connector/releases"
    with instance as client:
        assert client.get(metadata).status_code == 401
        assert client.get(f"{machine}/0.1.0/connector").status_code == 404
        _csrf(client)
        releases = client.get(metadata).json()
        assert [row["kind"] for row in releases] == ["connector", "bridge"]
        for release in releases:
            response = client.get(f"{machine}/{release['version']}/{release['kind']}")
            assert response.status_code == 200
            assert response.headers["Content-Type"] == "application/zip"
            assert response.headers["X-Connector-SHA256"] == release["sha256"]
            assert len(response.content) == release["size"]
            assert release["runtime"]["versions"] == ["0.21.5"]
            assert release["api_versions"] == ["v1"]
            assert release["released_on"] and release["changelog"] and release["signature"] is None
            target = tmp_path / "downloaded.zip"
            target.write_bytes(response.content)
            assert "connector/install.py" in verify_archive(target, release["sha256"])
    with TestClient(create_app(settings)) as disabled:
        assert disabled.get(f"{machine}/0.3.1/connector").status_code == 404
