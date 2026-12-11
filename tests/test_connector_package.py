import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pytest
from connector.common import VERSION
from connector.common.helper import Configuration, Helper, read_credential, save_credential
from connector.common.http import ConnectorError
from connector.common.package import verify_archive
from connector.distribution import BRIDGE_FILENAME, FILENAME, METADATA, PACKAGE, build
from fastapi.testclient import TestClient
from test_compute_api import compute as compute

from agentcore.config import Settings
from agentcore.main import create_app


def test_reproducible_package_excludes_state_and_credentials(tmp_path):
    archive = tmp_path / FILENAME
    first = build(archive)
    assert first == build(tmp_path / "second.zip")
    with ZipFile(archive) as package:
        assert package.namelist() == sorted(PACKAGE + METADATA)
        config = json.loads(package.read("connector/hermes/agentcore/config.example.json"))
        assert config["collection_mode"] == "disabled" and config["telemetry_enabled"] is False
        assert not any(name.endswith(".credential") for name in package.namelist())
    verified = verify_archive(archive, first)
    manifest = json.loads(verified["manifest.json"])
    assert manifest["api_versions"] == ["v1"] and manifest["version"] == VERSION
    assert manifest["kind"] == "connector" and manifest["runtime"]["versions"] == ["0.21.5"]
    assert Settings().connector_archive.name == FILENAME
    assert Settings().ai_bridge_archive.name == BRIDGE_FILENAME
    with pytest.raises(ConnectorError, match="package_integrity_failed"):
        verify_archive(archive, "0" * 64)


def test_archive_rejects_noncanonical_entries_even_with_matching_outer_digest(tmp_path):
    archive = tmp_path / "synthetic-archive.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("connector/../other", "synthetic placeholder")
    digest = sha256(archive.read_bytes()).hexdigest()
    with pytest.raises(ConnectorError, match="invalid_package"):
        verify_archive(archive, digest)


def test_helper_refuses_privileged_operations_and_invalid_configuration(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "origin": "http://127.0.0.1:8000",
                "synthetic_loopback_port": 17984,
            }
        ),
        encoding="utf-8",
    )
    config = Configuration.load(path)
    helper = Helper(config)
    for operation in ("enroll", "report_event", "report_usage", "_send"):
        with pytest.raises(ConnectorError, match="operation_forbidden"):
            helper.dispatch(operation, {})
    with pytest.raises(ConnectorError, match="collection_disabled"):
        helper.dispatch("submit_script", {"approval_ref": "unused"})
    key = "S" * 43
    save_credential(config.credential, key)
    assert read_credential(config.credential) == key
    path.write_text(
        '{"origin":"https://outside.invalid","synthetic_loopback_port":17984}', encoding="utf-8"
    )
    with pytest.raises(ConnectorError, match="invalid_helper_config"):
        Configuration.load(path)


def test_archive_download_and_active_owners_require_admin(compute, tmp_path: Path):
    _, _, settings, _ = compute
    archive = tmp_path / FILENAME
    digest = build(archive)
    with TestClient(
        create_app(settings.model_copy(update={"connector_archive": archive}))
    ) as client:
        package_route = "/api/v1/admin/connector-package"
        owners_route = "/api/v1/admin/agent-owners"
        assert client.get(package_route).status_code == 401
        assert client.get(owners_route).status_code == 401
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
        owners = client.get(owners_route).json()
        assert [owner["username"] for owner in owners] == ["synthetic-admin"]
        response = client.get(package_route)
        assert response.status_code == 200
        assert response.headers["Content-Type"] == "application/zip"
        assert (
            response.headers["X-Connector-SHA256"] == digest == sha256(response.content).hexdigest()
        )
