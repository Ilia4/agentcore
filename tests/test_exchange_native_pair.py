"""Synthetic integration through authenticated publication and membership revocation."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from connector.hermes.exchange import scan
from connector.hermes.exchange_upload import transfer
from connector.hermes.reuse import authorized_action
from sqlalchemy import select
from test_ai_bridge import PROJECT, connect_bridge, csrf
from test_exchange_pilot import PYTHON, SOURCE, isolated
from test_exchange_workflow import DOCUMENT, REVIEW, URL
from test_scripts_api import catalog as catalog

from agentcore.identity.models import User


def synthetic_agent(client, project, scopes, owner=None):
    invitation = client.post(
        "/api/v1/admin/agent-invitations",
        json={"project_slug": project, "scopes": scopes, "owner_id": owner},
        headers={"X-CSRF-Token": client.cookies["agentcore_csrf"]},
    ).json()
    response = client.post(
        "/api/v1/agents/enroll",
        json={
            "invitation_token": invitation["token"],
            "name": project,
            "runtime": "hermes",
            "runtime_version": "0.21.5",
        },
    )
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json()["key"]["token"]}


@pytest.mark.skipif(not SOURCE or not PYTHON, reason="Explicit native Hermes runtime required")
def test_real_hermes_tools_synthetic_judges(catalog, tmp_path):
    """Routing test. It is not a model-driven operational result."""
    client, database = catalog
    client.app.state.settings.ai_synthetic_mode = True
    author = synthetic_agent(client, PROJECT, ["skills:submit"])
    reviewer, r = connect_bridge(client, roles=["reviewer"])

    a, b = tmp_path / "a", tmp_path / "b"
    made = isolated(
        a,
        "from tools.skill_manager_tool import skill_manage\n"
        "print(skill_manage(action='create',name='summary',category='synthetic',"
        "content=" + repr(DOCUMENT) + "))",
    )
    assert made["success"]
    state = tmp_path / "state"
    category = a / "skills/synthetic"
    aid = uuid4()
    (proposal,) = scan(state, category, aid)
    assert list(scan(state, category, aid)) == []

    class InProcessAuthor:
        def submit_native(self, body):
            response = client.post(URL, headers=author, json=body)
            assert response.status_code == 201
            return response.json()

    first = transfer(InProcessAuthor(), state, category, aid, "summary", proposal["digest"])
    assert transfer(InProcessAuthor(), state, category, aid, "summary", proposal["digest"]) == first
    base = "/api/v1/exchange"
    with database.session.begin() as db:
        owner = db.scalars(select(User)).one()
        employee = User(
            username="synthetic-collaborator",
            role_name="admin",
            password_hash=owner.password_hash,
            is_platform_owner=False,
        )
        db.add(employee)
        db.flush()
        publisher = str(owner.id)
        consumer = str(employee.id)
    scoped = synthetic_agent(client, PROJECT, ["tools:search", "events:write"], consumer)
    outsider = synthetic_agent(
        client, "synthetic-unrelated", ["tools:search", "events:write"], consumer
    )
    grants = base + "/memberships"

    def membership(user, project, enabled):
        return client.post(
            grants,
            headers=csrf(client),
            json=dict(user_id=user, organization="synthetic", project=project, enabled=enabled),
        )

    assert membership(publisher, PROJECT, True).status_code == 200
    assert (
        client.post(
            URL + "/" + first["id"] + "/audience?audience=project", headers=csrf(client)
        ).status_code
        == 200
    )
    path = base + "/review/" + reviewer["id"]
    assert (
        client.post(base + "/review/" + first["id"] + "/request", headers=csrf(client)).status_code
        == 200
    )
    job = client.post(path + "/next", headers=r).json()["job"]
    assert job["digest"] == first["digest"]
    assert client.post(path + "/next", headers=r).json() == {"job": None}

    def complete(prefix, token, task, **result):
        return client.post(
            prefix + "/" + task["id"] + "/complete",
            headers=token,
            json={"digest": task["digest"], "claim": task["claim"], **result},
        )

    assert complete(path, r, job, **REVIEW).json()["status"] == "awaiting_approval"
    row = client.get(base + "/library").json()[0]
    assert row["document"].replace("\r\n", "\n").strip() == DOCUMENT.strip()
    decision = dict(
        digest=row["digest"],
        revision=row["revision"],
        audience="project",
        report_id=row["report_id"],
        reviewed_document=True,
    )
    target = URL + "/" + row["id"]
    assert (
        client.post(
            target + "/publish", headers=csrf(client), json={**decision, "audience": "organization"}
        ).status_code
        == 409
    )
    assert client.post(target + "/publish", headers=csrf(client), json=decision).status_code == 200
    assert client.post(base + "/search", headers=scoped).json() == {"items": []}
    assert membership(consumer, PROJECT, True).status_code == 200
    items = client.post(base + "/search", headers=scoped).json()["items"]
    assert len(items) == 1 and items[0]["digest"] == row["digest"]
    assert not (
        {"agent", "author", "agent_id", "analysis", "report_id", "project"} & items[0].keys()
    )
    assert client.post(base + "/search", headers=outsider).json() == {"items": []}
    fetch = {"id": row["id"], "digest": row["digest"]}
    assert client.post(base + "/download", headers=scoped, json=fetch).json()["files"] == {
        "SKILL.md": row["document"]
    }

    class InProcessEmployee:
        config = SimpleNamespace(telemetry=True, credential=state / "synthetic")

        def __init__(self):
            self.client = self

        def identity(self, client_arg):
            return dict(id=customer, runtime="hermes", runtime_version=row["runtime_version"])

        def fetch_native(self, key, digest):
            response = client.post(
                base + "/download", headers=scoped, json=dict(id=key, digest=digest)
            )
            assert response.status_code == 200
            return response.json()

        def native_feedback(self, body):
            r = client.post(base + "/feedback", headers=scoped, json=body)
            assert r.status_code == 200
            return r.json()

    customer = str(uuid4())
    b.mkdir()
    (b / "skills").mkdir()
    pin = state / "native-pins.txt"
    pin.write_text(f"{customer} {b} {row['id']} {row['digest']}\n", encoding="utf-8")
    pin.chmod(0o600)
    helper = InProcessEmployee()
    from connector.common.http import ConnectorError

    with pytest.raises(ConnectorError):
        authorized_action(helper, "reuse_skill", {**fetch, "digest": "a" * 64})
    installed = authorized_action(helper, "reuse_skill", fetch)
    assert installed["installed"] and installed["name"] == "summary"
    assert installed["telemetry"] == "recorded"
    assert not authorized_action(helper, "reuse_skill", fetch)["installed"]
    assert isolated(
        b,
        "from tools.skills_tool import _find_all_skills\nimport json\n"
        "print(json.dumps({'found':any(item.get('name')=='summary' "
        "for item in _find_all_skills())}))",
    ) == {"found": True}
    event = {**fetch, "event_id": str(uuid4()), "outcome": "success"}
    # This synthetic feedback tests attribution. There is no model inference in this test.
    for _ in range(2):
        authorized_action(helper, "skill_result", event)
    stats = client.get(base + "/analytics?synthetic=true").json()
    assert stats[0]["uses"] == 1 and stats[0]["reuse"] == 1
    assert membership(consumer, PROJECT, False).status_code == 200
    assert client.post(base + "/download", headers=scoped, json=fetch).status_code == 404
