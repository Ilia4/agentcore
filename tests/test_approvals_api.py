from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from test_patterns_groups import analyze, csrf, observation, upload
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll

from agentcore.approvals.models import ApprovalDecision, ApprovalRequirement, BuildRequest
from agentcore.jobs.models import Job
from agentcore.scripts.models import Script

API = "/api/v1/approvals"
PROJECT = "synthetic-approvals"
MEDIAN = "import statistics\ndef center(rows):\n    return statistics.median(rows)\n"
ROUND = "import statistics\ndef center(rows):\n    return round(statistics.median(rows), 2)\n"


def observed_proposal(client, database, project=PROJECT, code=MEDIAN, description="median values"):
    agent = enroll(client, project, ["scripts:submit", "events:write"])
    source = upload(client, agent, code, "Synthetic median", description)
    for _ in range(3):
        observation(client, agent, source, uuid4())
    analyze(client, database, project=project)
    return source, agent


def proposals(client, **params):
    reply = client.get(API, params={"stage": "proposal", **params})
    assert reply.status_code == 200, reply.text
    return reply.json()


def stamp(view):
    return {
        "evidence_version": view["evidence_version"],
        "evidence_digest": view["evidence_digest"],
        "expected_decision_id": view["last_decision_id"],
    }


def decision(view, action, **kwargs):
    return {
        **stamp(view),
        "request_key": str(uuid4()),
        "action": action,
        "reason": "reviewed",
        **kwargs,
    }


def detail(client, view):
    reply = client.get(API + "/" + view["id"])
    assert reply.status_code == 200, reply.text
    return reply.json()


def act(client, view, action=None, **kw):
    data = action if isinstance(action, dict) else decision(view, action, **kw)
    return client.post(API + "/" + view["id"] + "/decisions", headers=csrf(client), json=data)


def test_one_waiting_request_and_idempotent_concurrent_decisions(catalog):
    client, database = catalog
    source, agent = observed_proposal(client, database)
    [view] = proposals(client, status="pending")["items"]
    assert view["candidate"]["source_ids"] == [source["id"]]
    payload = decision(
        view, "approve", requirements={"rules_reviewed": True, "nulls": "Skip empty cells"}
    )
    assert client.post(API + "/" + view["id"] + "/decisions", json=payload).status_code == 403
    assert act(client, view, {**payload, "evidence_digest": "0" * 64}).status_code == 409
    assert act(client, view, "approve").status_code == 422
    with ThreadPoolExecutor(2) as pool:
        futures = [
            pool.submit(act, client, view, body)
            for body in (payload, dict(payload, request_key=str(uuid4())))
        ]
        concurrent = [future.result() for future in futures]
    assert sorted(row.status_code for row in concurrent) == [200, 409]
    successful = next(row for row in concurrent if row.status_code == 200)
    approved = detail(client, view)
    assert approved["build"]["status"] == "awaiting_builder"
    assert not approved["build"]["requires_reconsideration"]
    assert approved["requirements"]["nulls"] == "Skip empty cells"
    with database.session() as db:
        assert len(db.scalars(select(BuildRequest)).all()) == 1
        assert len(db.scalars(select(ApprovalDecision)).all()) == 1
        assert len(db.scalars(select(ApprovalRequirement)).all()) == 1
        assert set(db.scalars(select(Job.kind))) == {"pattern.analyze"}
        saved = db.scalars(select(ApprovalDecision)).one()
        payload["request_key"] = str(saved.request_key)
    assert act(client, view, payload).json()["id"] == successful.json()["id"]
    assert act(client, view, dict(payload, reason="other")).status_code == 409

    analyze(client, database, project=PROJECT, refresh=True)
    assert not detail(client, view)["build"]["requires_reconsideration"]
    observation(client, agent, source, uuid4())
    analyze(client, database, project=PROJECT, refresh=True)
    changed = detail(client, view)
    assert changed["decision_status"] == "approved" and changed["evidence_status"] == "changed"
    assert changed["build"]["requires_reconsideration"]
    assert act(client, changed, "restore").status_code == 200
    restored = detail(client, view)
    response = act(client, restored, "approve", requirements={"rules_reviewed": True})
    assert response.status_code == 200, response.text
    assert detail(client, view)["build"]["id"] == approved["build"]["id"]
    with database.session.begin() as db:
        db.get_one(Script, UUID(source["id"])).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    expired = detail(client, view)
    assert expired["evidence_status"] == "stale" and expired["build"]["requires_reconsideration"]


def test_rejection_deferral_and_new_evidence(catalog):
    client, database = catalog
    source, agent = observed_proposal(client, database)
    [view] = proposals(client)["items"]
    assert proposals(client, category="tables", q="median", min_tasks=3, sort="cost")["total"] == 1
    assert proposals(client, priority="high")["total"] == 0
    assert act(client, view, "defer").status_code == 200
    assert proposals(client, status="pending")["total"] == 0
    assert act(client, detail(client, view), "restore").status_code == 200
    assert act(client, detail(client, view), "reject", reason="different_rules").status_code == 200
    history = client.get(API + "/history", params={"limit": 1}).json()
    assert history["total"] == 3 and history["items"][0]["action"] == "reject"
    analyze(client, database, project=PROJECT, refresh=True)
    assert proposals(client, status="pending")["total"] == 0
    observation(client, agent, source, uuid4())
    analyze(client, database, project=PROJECT, refresh=True)
    [pending] = proposals(client, status="pending")["items"]
    assert pending["evidence_status"] == "changed" and pending["decision_status"] == "rejected"
    assert (
        act(
            client, pending, "request_changes", requirements={"filtering": "Exclude draft"}
        ).status_code
        == 200
    )
    assert detail(client, view)["requirements"]["filtering"] == "Exclude draft"
    with database.session() as db:
        assert db.scalars(select(BuildRequest)).first() is None


def test_merge_keeps_provenance_and_rejects_another_project(catalog):
    client, database = catalog
    first, _ = observed_proposal(client, database)
    second, _ = observed_proposal(client, database, code=ROUND)
    observed_proposal(client, database, project="synthetic-unrelated")
    [left, right] = proposals(client, project=PROJECT)["items"]
    [foreign] = proposals(client, project="synthetic-unrelated")["items"]
    assert (
        act(
            client, left, "merge", target={**stamp(foreign), "candidate_id": foreign["id"]}
        ).status_code
        == 404
    )
    result = act(client, left, "merge", target={**stamp(right), "candidate_id": right["id"]})
    assert result.status_code == 200, result.text
    assert detail(client, left)["status"] == "merged"
    assert set(detail(client, right)["candidate"]["source_ids"]) == {first["id"], second["id"]}
