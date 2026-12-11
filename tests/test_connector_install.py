import os
from pathlib import Path

import pytest
from connector.common.http import ConnectorError
from connector.distribution import build
from connector.install import _arguments, install
from test_ai_native_pilot import serve_app
from test_scripts_api import catalog as catalog

from agentcore.main import create_app


def options(tmp_path, *, origin="http://127.0.0.1:8000"):
    profile = tmp_path / "synthetic-hermes"
    profile.mkdir()
    bundle = tmp_path / "connector.zip"
    digest = build(bundle)
    return _arguments().parse_args(
        [
            "install",
            "--archive",
            str(bundle),
            "--sha256",
            digest,
            "--origin",
            origin,
            "--profile-dir",
            str(profile),
            "--component",
            "client",
            "--synthetic-port",
            "17984",
        ]
    )


def test_install_is_idempotent_and_preserves_other_profile_files(tmp_path, monkeypatch):
    args = options(tmp_path)
    assert args.profile_dir
    settings = args.profile_dir / "config.yaml"
    settings.write_text("model: synthetic-unchanged\n", encoding="utf-8")
    neighbor = args.profile_dir / "skills" / "existing"
    neighbor.mkdir(parents=True)
    (neighbor / "SKILL.md").write_text("unchanged", encoding="utf-8")
    monkeypatch.setattr(
        "connector.install.hermes",
        lambda _, profile, *argv: (
            "Hermes Agent v0.21.5+synthetic\n"
            if argv == ("--version",)
            else "│ agentcore │ loaded │"
        ),
    )
    with serve_app(create_app()) as origin:
        args.origin = origin
        first = install(args)
        assert first["skill_discovered"] is True and first["tls_verified"] is False
        assert first == install(args)
        assert settings.read_text(encoding="utf-8") == "model: synthetic-unchanged\n"
        assert (neighbor / "SKILL.md").read_text(encoding="utf-8") == "unchanged"
        args.synthetic_port = 17985
        with pytest.raises(ConnectorError, match="installation_configuration_conflict"):
            install(args)
    assert not list(args.profile_dir.rglob("*.credential"))


def test_install_rejects_unmanaged_skill_and_unsupported_runtime(tmp_path, monkeypatch):
    args = options(tmp_path)
    config = args.profile_dir / "skills" / "agentcore"
    config.mkdir(parents=True)
    (config / "SKILL.md").write_text("previous skill", encoding="utf-8")
    monkeypatch.setattr("connector.install.hermes", lambda *args: "Hermes Agent v0.22.0\n")
    with pytest.raises(ConnectorError, match="unsupported_hermes_version"):
        install(args)
    monkeypatch.setattr("connector.install.hermes", lambda *args: "Hermes Agent v0.21.5\n")
    with serve_app(create_app()) as origin:
        args.origin = origin
        with pytest.raises(ConnectorError, match="existing_unmanaged_skill"):
            install(args)
    assert (config / "SKILL.md").read_text(encoding="utf-8") == "previous skill"


def test_wrong_ca_fingerprint_stops_before_api_access(tmp_path, monkeypatch):
    args = options(tmp_path)
    args.ca_file = tmp_path / "synthetic-ca.pem"
    args.ca_file.write_text("synthetic bytes", encoding="ascii")
    args.ca_sha256 = "0" * 64
    monkeypatch.setattr("connector.install.hermes", lambda *args: "Hermes Agent v0.21.5\n")
    with pytest.raises(ConnectorError, match="trusted_ca_integrity_failed"):
        install(args)


def test_pinned_native_hermes_discovers_verified_install(catalog, tmp_path):
    executable = os.environ.get("AGENTCORE_NATIVE_HERMES_EXECUTABLE")
    python, source = (
        os.environ.get(f"AGENTCORE_NATIVE_HERMES_{suffix}") for suffix in ("PYTHON", "SOURCE")
    )
    if not executable or not python or not source:
        pytest.skip("Set paths to the verified Hermes 0.21.5 launcher and local runtime checkout")
    client, _ = catalog
    args = options(tmp_path)
    args.hermes = Path(executable)
    args.hermes_python, args.hermes_source = Path(python), Path(source)
    with serve_app(client.app) as origin:
        args.origin = origin
        report = install(args)
        assert report["runtime_version"] == "0.21.5"
        assert report["skill_discovered"] is True
        assert install(args) == report
