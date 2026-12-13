import os
import sys
from pathlib import Path

import pytest
from connector.common.http import ConnectorError
from connector.distribution import build
from connector.hermes.bridge.install import run
from connector.install import _arguments
from test_ai_native_pilot import serve_app
from test_scripts_api import catalog as catalog

from agentcore.main import create_app


def _options(tmp_path, *, origin="http://127.0.0.1:8000"):
    archive = tmp_path / "bridge.zip"
    return _arguments().parse_args(
        [
            "install",
            "--kind",
            "bridge",
            "--archive",
            str(archive),
            "--sha256",
            build(archive, bridge=True),
            "--origin",
            origin,
            "--profile-dir",
            str(tmp_path / "synthetic-bridge"),
            "--state-dir",
            str(tmp_path / "operator"),
            "--hermes-python",
            sys.executable,
            "--hermes-source",
            str(tmp_path),
            "--synthetic-provider",
            "http://127.0.0.1:9881",
            "--name",
            "Synthetic Bridge",
            "--role",
            "reviewer",
        ]
    )


def test_bridge_installer_rejects_work_profile_public_gateway_and_connector_zip(tmp_path):
    args = _options(tmp_path, origin="https://agentcore.example.invalid")
    args.profile_dir.mkdir(mode=0o700)
    existing = args.profile_dir / "config.yaml"
    existing.write_text("model: synthetic-unchanged\n")
    with pytest.raises(ConnectorError, match="separate_empty_bridge_profile_required"):
        run(args)
    assert existing.is_file()
    args.profile_dir = tmp_path / "fresh"
    with pytest.raises(ConnectorError, match="bridge_requires_isolated_loopback"):
        run(args)
    args.sha256 = build(args.archive)
    with pytest.raises(ConnectorError, match="wrong_package_kind"):
        run(args)


def test_bridge_installer_registers_and_controls_pinned_hermes(catalog, tmp_path, monkeypatch):
    python = os.environ.get("AGENTCORE_NATIVE_HERMES_PYTHON")
    source = os.environ.get("AGENTCORE_NATIVE_HERMES_SOURCE")
    if not python or not source:
        pytest.skip("Set the verified local Hermes 0.21.5 Python and source paths")
    browser, _ = catalog
    settings = browser.app.state.settings
    settings.connector_machine_origin = "https://127.0.0.1:18444"
    settings.ai_synthetic_mode = True
    args = _options(tmp_path)
    settings.ai_bridge_archive = args.archive
    args.hermes_python, args.hermes_source = Path(python), Path(source)
    executable = os.environ.get("AGENTCORE_NATIVE_HERMES_EXECUTABLE")
    args.hermes = Path(executable) if executable else None
    csrf = {"X-CSRF-Token": browser.cookies["agentcore_csrf"]}
    setup = browser.post(
        "/api/v1/admin/connector-setups",
        headers=csrf,
        json={
            "kind": "bridge",
            "name": args.name,
            "project_slug": "synthetic-bridge-install",
            "roles": ["reviewer"],
        },
    )
    assert setup.status_code == 201, setup.text
    assert "--kind bridge" in setup.json()["instructions"]
    assert "--role reviewer" in setup.json()["instructions"]
    with serve_app(create_app(settings)) as origin:
        args.origin = origin
        receipt = run(args)
        assert receipt["runtime_version"] == "0.21.5"
        assert run(args) == receipt
        monkeypatch.setattr("connector.hermes.bridge.install.sys.stdin.isatty", lambda: True)
        monkeypatch.setattr(
            "connector.hermes.bridge.install.getpass.getpass", lambda _: setup.json()["invitation"]
        )
        args.command = "enroll"
        agent = run(args)
        assert run(args) == agent
        try:
            args.command = "start"
            assert run(args) == {"running": True}
            assert run(args) == {"running": True}
            args.command = "diagnose"
            report = run(args)
            assert report["roles"] == ["reviewer"] and report["usage"] is None
            setup_id = setup.json()["setup"]["id"]
            observed = browser.get(f"/api/v1/admin/connector-setups/{setup_id}").json()
            assert observed["connected"] and observed["agent_id"] == agent["agent_id"]
        finally:
            args.command = "stop"
            assert run(args) == {"running": False}
        args.command = "uninstall"
        assert run(args)["removed"] and not (args.state_dir / "agent.credential").exists()
