"""Synthetic provenance tests and a real optional, clean native CLI check."""

import argparse
import os
from hashlib import sha256
from pathlib import Path

import pytest
from connector import install
from connector.common.http import ConnectorError
from connector.distribution import HERMES_VERSIONS


def test_metadata_requires_matching_trees(tmp_path, monkeypatch):
    root = tmp_path / "hermes"
    profile = root / "installs" / "synthetic" / "environments" / "fixture" / "workspace"
    python = profile.parent / "venv" / "python.exe"
    release = root / "hermes-agent"
    for folder in (profile, release):
        for name in install.RUNTIME_FILES:
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"# Synthetic marker; never executed")
    monkeypatch.setattr(
        install, "RUNTIME_DIGEST", sha256((profile / "run_agent.py").read_bytes()).hexdigest()
    )
    stamp = release / "install-stamp.json"
    assert install.installed_release(profile, python, tmp_path) is None
    stamp.write_text('{"baseVersion":"0.21.5","dirty":false}')
    assert install.installed_release(profile, python, tmp_path) == release
    assert install.installed_release(profile, tmp_path / "other", tmp_path) is None
    (profile / "tools/skills_tool.py").write_text("# Changed synthetic module")
    assert install.installed_release(profile, python, tmp_path) is None


def test_unknown_without_proof_fails_closed(monkeypatch, tmp_path):
    opts = argparse.Namespace(
        hermes_python=tmp_path / "python.exe", hermes_source=tmp_path, hermes=None
    )
    monkeypatch.setattr(install, "hermes", lambda *_: "Hermes Agent vunknown\n")
    with pytest.raises(ConnectorError, match="unsupported_hermes_version"):
        install.runtime_version(opts, tmp_path)


def test_real_hermes_version_if_configured(tmp_path, monkeypatch):
    source = os.environ.get("AGENTCORE_NATIVE_HERMES_SOURCE")
    executable = os.environ.get("AGENTCORE_NATIVE_HERMES_PYTHON")
    if not (source and executable):
        pytest.skip("Explicit native Hermes required")
    for key in ("USERPROFILE", "HOME", "APPDATA"):
        monkeypatch.setenv(key, str(tmp_path))
    opts = argparse.Namespace(
        hermes_python=Path(executable), hermes_source=Path(source), hermes=None
    )
    assert install.runtime_version(opts, tmp_path) in HERMES_VERSIONS
