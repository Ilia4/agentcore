"""Opt-in native tools in two disposable Hermes profiles, with no inference."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from connector.common.skill_tree import checksums, content_id
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll

SOURCE = os.environ.get("AGENTCORE_NATIVE_HERMES_SOURCE")
PYTHON = os.environ.get("AGENTCORE_NATIVE_HERMES_PYTHON")
MARKDOWN = """---
name: synthetic-summary
description: Synthetic summary for a fixture.
---
# Summary
Count synthetic items and list the total.
"""


def isolated(root: Path, code: str) -> dict:
    assert SOURCE and PYTHON
    root.mkdir(exist_ok=True)
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR") if k in os.environ}
    env.update(
        HERMES_HOME=str(root),
        HOME=str(root),
        USERPROFILE=str(root),
        LOCALAPPDATA=str(root),
        APPDATA=str(root),
        PYTHONPATH=SOURCE,
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        HERMES_DISABLE_AUTO_UPDATE="1",
        HERMES_NO_PLUGINS="1",
    )
    reply = subprocess.run(
        [PYTHON, "-c", code], env=env, cwd=root, capture_output=True, timeout=30, check=True
    )
    return json.loads(reply.stdout.decode().splitlines()[-1])


@pytest.mark.skipif(not SOURCE or not PYTHON, reason="Explicit isolated Hermes runtime required")
def test_native_profiles_stop_before_unverified_install(catalog, tmp_path):
    author, consumer = tmp_path / "a", tmp_path / "b"
    created = isolated(
        author,
        "from tools.skill_manager_tool import skill_manage\n"
        "print(skill_manage(action='create',name='synthetic-summary',"
        "category='synthetic',content=" + repr(MARKDOWN) + "))",
    )
    assert created["success"]
    data = (author / "skills/synthetic/synthetic-summary/SKILL.md").read_bytes()
    raw = {"SKILL.md": data}
    client, _ = catalog
    a = enroll(client, "synthetic-pilot", ["skills:submit"])
    b = enroll(client, "synthetic-pilot", ["tools:search"])
    payload = dict(
        format=1,
        category="synthetic",
        slug="synthetic-summary",
        files={"SKILL.md": data.decode()},
        checksums=checksums(raw),
        digest=content_id(raw),
    )
    route = "/api/v1/exchange"
    first = client.post(route + "/submissions", headers=a, json=payload)
    assert first.status_code == 201
    receipt = first.json()
    assert client.post(route + "/submissions", headers=a, json=payload).json() == receipt
    assert receipt["status"] == "quarantined"
    assert client.post(route + "/search", headers=b).json() == {"items": []}
    assert (
        client.post(
            route + "/download", headers=b, json={"id": receipt["id"], "digest": receipt["digest"]}
        ).status_code
        == 404
    )
    assert isolated(
        consumer,
        "from tools.skills_tool import _find_all_skills\nimport json\n"
        "print(json.dumps({'found':any(item.get('name')=='synthetic-summary'"
        " for item in _find_all_skills())}))",
    ) == {"found": False}
    assert not list((consumer / "skills").rglob("synthetic-summary/SKILL.md"))
