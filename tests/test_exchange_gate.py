"""Synthetic native Tester and admission policy on a real, disposable database."""

from uuid import UUID

import pytest
from connector.common.skill_tree import content_id
from sqlalchemy import select
from test_exchange_upload import URL, upload
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll

from agentcore.db.models import Agent
from agentcore.registry.models import SkillPackage
from agentcore.registry.native import NativeReport, NativeSubmission
from agentcore.testing.gate import native_admission
from agentcore.testing.native_tester import test_package as analyze

DOCUMENT = (
    "---\nname: summary\ndescription: Synthetic"
    " summary.\n---\n# Summary\nCount the synthetic items."
)


@pytest.mark.parametrize(
    ("extra", "state"),
    [
        ({}, "passed"),
        ({"x.py": "def f(): return 1"}, "requires_m10b"),
        ({"x.sh": "# Synthetic"}, "requires_m10b"),
        ({"templates/x.md": "safe"}, "blocked"),
    ],
)
def test_native_policy_is_not_a_runtime(extra, state):
    files = {"SKILL.md": DOCUMENT, **extra}
    digest = content_id({k: v.encode() for k, v in files.items()})
    report = analyze(files, digest, "summary")
    assert report["disposition"] == state and report["digest"] == digest
    assert analyze(files, "a" * 64, "summary")["disposition"] != "passed"
    assert analyze(files, digest, "other")["disposition"] != "passed"


def test_executable_reports_cannot_be_substituted(catalog):
    client, database = catalog
    headers = enroll(client, "synthetic-one", ["skills:submit", "tools:search"])
    payload = upload()
    payload["files"] = {"SKILL.md": DOCUMENT, "scripts/a.py": "def sample(): return 1"}
    raw = {k: v.encode() for k, v in payload["files"].items()}
    from connector.common.skill_tree import checksums

    payload.update(checksums=checksums(raw), digest=content_id(raw))
    result = client.post(URL, headers=headers, json=payload).json()
    path = URL + "/" + result["id"]
    binding = {"digest": result["digest"], "revision": 1}
    csrf = {"X-CSRF-Token": client.cookies["agentcore_csrf"]}
    assert client.post(path + "/test", json=binding).status_code == 403
    assert (
        client.post(path + "/test", headers=csrf, json={**binding, "revision": 2}).status_code
        == 404
    )
    report = client.post(path + "/test", json=binding, headers=csrf).json()
    assert report["disposition"] == "requires_m10b"
    assert client.post(
        path + "/publish",
        headers=csrf,
        json={
            **binding,
            "report_id": report["id"],
            "audience": "private",
            "reviewed_document": True,
        },
    ).status_code in (403, 409)
    with database.session() as db:
        item = db.scalar(select(NativeSubmission))
        row = db.get_one(NativeReport, UUID(report["id"]))
        assert row.evidence["digest"] == item.digest and not row.approved_by
        assert not native_admission(db, item, db.get_one(Agent, item.agent_id), row)
        assert db.get_one(SkillPackage, item.package_id).digest == item.digest
    assert client.post("/api/v1/exchange/search", headers=headers).json() == {"items": []}
