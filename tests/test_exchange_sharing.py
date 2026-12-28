"""Synthetic integration through authenticated publication and membership revocation."""

from sqlalchemy import select
from test_ai_bridge import PROJECT, connect_bridge, csrf
from test_exchange_workflow import DOCUMENT, REVIEW, URL, upload_doc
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


def test_two_fixture_owners_through_real_gate(catalog):
    client, database = catalog
    client.app.state.settings.ai_synthetic_mode = True
    author = synthetic_agent(client, PROJECT, ["skills:submit"])
    reviewer, r = connect_bridge(client, roles=["reviewer"])

    first = upload_doc(client, author)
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
    scoped = synthetic_agent(client, PROJECT, ["tools:search"], consumer)
    outsider = synthetic_agent(client, "synthetic-unrelated", ["tools:search"], consumer)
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
    assert row["document"] == DOCUMENT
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
        "SKILL.md": DOCUMENT
    }
    assert membership(consumer, PROJECT, False).status_code == 200
    assert client.post(base + "/download", headers=scoped, json=fetch).status_code == 404
    assert membership(consumer, PROJECT, True).status_code == 200
    assert client.post(target + "/revoke", headers=csrf(client)).status_code == 200
    assert client.post(base + "/download", headers=scoped, json=fetch).status_code == 404
