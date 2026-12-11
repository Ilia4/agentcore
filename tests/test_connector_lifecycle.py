import json
import shutil
import socket
import sys
from pathlib import Path

from connector import lifecycle
from connector.common.api_client import AgentCoreClient
from connector.common.helper import save_credential
from connector.distribution import build
from connector.install import _arguments, install, manage, private_state
from test_ai_native_pilot import serve_app
from test_connector_install import options
from test_scripts_api import catalog as catalog

from agentcore.main import create_app

ROOT = Path(__file__).resolve().parents[1]


def test_managed_helper_starts_once_reports_heartbeat_and_preserves_outbox(
    catalog, tmp_path, monkeypatch
):
    browser, _ = catalog
    state = private_state(tmp_path / "synthetic-state")
    release = tmp_path / "synthetic-release"
    shutil.copytree(
        ROOT / "connector", release / "connector", ignore=shutil.ignore_patterns("__pycache__")
    )
    monkeypatch.setattr(lifecycle, "python_in", lambda _: Path(sys.executable))
    with socket.socket() as binding:
        binding.bind(("127.0.0.1", 0))
        port = binding.getsockname()[1]
    with serve_app(browser.app) as origin:
        request = browser.post(
            "/api/v1/admin/agent-invitations",
            headers={"X-CSRF-Token": browser.cookies["agentcore_csrf"]},
            json={"project_slug": "synthetic-install", "scopes": ["tools:search", "events:write"]},
        )
        assert request.status_code == 201
        enrolled = AgentCoreClient(origin, allow_local_http=True).enroll(
            request.json()["token"],
            name="Synthetic lifecycle",
            runtime="hermes",
            save_key=lambda value: save_credential(state / "agent.credential", value),
        )
        (state / "config.json").write_text(
            json.dumps(
                {
                    "origin": origin,
                    "synthetic_loopback_port": port,
                    "telemetry_enabled": True,
                }
            )
        )
        try:
            assert lifecycle.start(state, release) == {"running": True}
            created = (state / lifecycle.READY).stat().st_mtime_ns
            assert lifecycle.start(state, release) == {"running": True}
            assert (state / lifecycle.READY).stat().st_mtime_ns == created
            report = lifecycle.diagnose(state, release)
            assert report["agent_id"] == enrolled["agent"]["id"]
            assert report["helper_running"] and report["search"] == "available"
            assert report["heartbeat"] and report["buffer"] is not None
        finally:
            assert lifecycle.stop(state) == {"running": False}
        assert (state / "events.sqlite").is_file() and (state / "agent.credential").is_file()
        assert not lifecycle.is_running(state)


def test_explicit_update_and_uninstall_target_one_profile(tmp_path, monkeypatch):
    args = options(tmp_path)
    monkeypatch.setattr(
        "connector.install.hermes",
        lambda _, profile, *argv: (
            "Hermes Agent v0.21.5\n" if argv == ("--version",) else "│ agentcore │ loaded │"
        ),
    )
    with serve_app(create_app()) as origin:
        args.origin = origin
        assert install(args)["skill_discovered"]
        monkeypatch.setattr("connector.distribution.VERSION", "0.2.1")
        args.sha256 = build(args.archive)
        args.command = "update"
        updated = install(args)
        assert updated["skill_discovered"] and updated["version"] == "0.2.1"
    uninstall = _arguments().parse_args(["uninstall", "--profile-dir", str(args.profile_dir)])
    assert manage(uninstall)["removed"]
    assert not (args.profile_dir / "skills" / "agentcore").exists()
