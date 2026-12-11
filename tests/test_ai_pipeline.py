import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_ai_bridge import AI, PROJECT, connect_bridge
from test_ai_budget import policy
from test_ai_packages import synthetic_package
from test_ai_reviewer import synthetic_review
from test_approvals_acceptance import approve
from test_approvals_api import act, detail, observed_proposal, proposals
from test_patterns_groups import csrf
from test_scripts_api import PASSWORD
from test_scripts_api import catalog as catalog

from agentcore.ai.models import AIJob
from agentcore.approvals.models import PublicationReview
from agentcore.compute.models import ToolExecution
from agentcore.db.models import User
from agentcore.jobs.worker import run_one
from agentcore.main import create_app
from agentcore.pipeline.models import PipelineRun
from agentcore.pipeline.models import TesterRequest as PendingTester
from agentcore.registry.models import SkillActive

API = "/api/v1/pipelines"


def prepare(client, database, *, project=PROJECT, code=None, description="median values"):
    client.app.state.settings.ai_synthetic_mode = True
    args = {"code": code} if code is not None else {}
    source, _ = observed_proposal(client, database, project, description=description, **args)
    approved = approve(client, proposals(client, project=project)["items"][0])
    return source, approved


def launch(client, approval, *, consent=True):
    return client.post(
        API,
        headers=csrf(client),
        json={"build_request_id": approval["build"]["id"], "allow_synthetic_transfer": consent},
    )


def tick(client, database):
    return run_one(database, client.app.state.settings)


def claim(client, agent):
    bridge, bearer = agent
    response = client.post(AI + "/jobs/claim", headers=bearer, json={"bridge_id": bridge["id"]})
    assert response.status_code == 200, response.text
    return response.json()["job"]


def complete(client, agent, job, result):
    _, bearer = agent
    response = client.post(
        f"{AI}/jobs/{job['job_id']}/complete",
        headers=bearer,
        json={
            **{key: job[key] for key in ("bridge_id", "attempt_id", "lease")},
            "status": "completed",
            "result": result,
            "usage": {
                "source": "synthetic",
                "provider": "loopback-fixture",
                "model": "synthetic-fixture",
                "session_id": "fixture-" + job["attempt_id"],
                "observed_calls": 1,
                "input_tokens": 10,
                "output_tokens": 5,
                "total_tokens": 15,
            },
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def draft(payload, *, changed=False, blocked=False, text_cleanup=False):
    """Prescribed fixture response. Neither these files nor their tests are executed."""
    answer = synthetic_package(
        payload["target_tool_id"], payload["target_version"], payload["approved_rules"]
    )
    manifest = json.loads(answer["files"]["manifest.json"])
    if text_cleanup:
        manifest.update(name="Synthetic text cleanup", purpose="Strip whitespace")
        manifest["input_schema"]["properties"]["rows"]["items"] = {"type": "string"}
        manifest["output_schema"]["properties"] = {
            "cleaned": {"type": "array", "items": {"type": "string"}}
        }
        manifest["output_schema"]["required"] = ["cleaned"]
        manifest["examples"] = [
            {"title": "Synthetic text", "input": {"rows": [" a "]}, "output": {"cleaned": ["a"]}}
        ]
        source = (
            "def run(parameters):\n"
            "    return {'cleaned': [row.strip() for row in parameters['rows']]}\n"
        )
    else:
        manifest.update(name="Synthetic median", purpose="Compute the median of a numeric column")
        manifest["output_schema"]["properties"] = {"median": {"type": ["number", "null"]}}
        manifest["output_schema"]["required"] = ["median"]
        manifest["examples"] = [
            {"title": "Synthetic median", "input": {"rows": [1, 2, 3]}, "output": {"median": 2}}
        ]
        source = (
            "from statistics import median\n\ndef run(parameters):\n    rows = parameters['rows']\n"
        )
        source += (
            "    return {'median': median(rows) if rows else None}\n"
            if changed
            else "    return {'median': median(rows)}\n"
        )
    answer["name"], answer["purpose"] = manifest["name"], manifest["purpose"]
    answer["files"]["manifest.json"] = json.dumps(manifest)
    answer["files"]["main.py"] = ("import os\n" if blocked else "") + source
    answer["files"]["README.md"] = "# Synthetic example\n"
    return answer


def test_pipeline_revision_digest_and_pending_tester(catalog):
    client, database = catalog
    _, approval = prepare(client, database)
    builder = connect_bridge(client, roles=["builder"])
    reviewer = connect_bridge(client, roles=["reviewer"])
    assert launch(client, approval, consent=False).status_code == 403
    with ThreadPoolExecutor(2) as pool:
        starts = list(pool.map(lambda _: launch(client, approval), range(2)))
    assert all(value.status_code == 201 for value in starts)
    runs = {value.json()["id"] for value in starts}
    [identity] = runs
    url = f"{API}/{identity}"
    assert client.get(url + "/sources").json()[0]["source_sha256"]
    assert client.get(url + "/usage").json()["observed_tokens"] is None
    assert tick(client, database)
    first = claim(client, builder)
    assert first["role"] == "builder"
    generated = draft(first["payload"])
    assert complete(client, builder, first, generated)["status"] == "completed"
    assert complete(client, builder, first, generated)["status"] == "completed"
    assert tick(client, database)
    review = claim(client, reviewer)
    assert review["role"] == "reviewer" and review["bridge_id"] != first["bridge_id"]
    initial_digest = review["payload"]["package_digest"]
    assert (
        complete(client, reviewer, review, synthetic_review(initial_digest, "changes_required"))[
            "status"
        ]
        == "completed"
    )
    assert tick(client, database)
    second = claim(client, builder)
    assert second["payload"]["review_findings"]
    complete(client, builder, second, draft(second["payload"], changed=True))
    assert tick(client, database)
    review = claim(client, reviewer)
    digest = review["payload"]["package_digest"]
    assert digest != initial_digest
    submitted = synthetic_review(digest)
    complete(client, reviewer, review, submitted)
    tick(client, database)
    assert complete(client, reviewer, review, submitted)["status"] == "completed"
    view = client.get(url).json()
    assert view["status"] == "awaiting_testing" and view["attempts"] == 2, view
    assert view["tester_request"]["digest"] == digest
    assert view["tester_request"]["independent_execution"] is False
    stages = client.get(url + "/stages").json()
    assert {"validating", "static_analysis", "reviewing", "revision"} <= {
        row["state"] for row in stages
    }
    attempts = client.get(url + "/attempts").json()
    assert [row["role"] for row in attempts] == ["builder", "reviewer", "builder", "reviewer"]
    usage = client.get(url + "/usage").json()
    assert usage["observed_tokens"] == 60 and usage["attempts_with_tokens"] == 4
    assert all(row["observed_cost"] is None for row in usage["meters"])
    assert len({row["usage"]["session_id"] for row in usage["meters"]}) == 4
    packages = client.get(url + "/packages").json()
    previous, final = packages
    files = client.get(url + "/packages/" + final["id"], params={"compare": previous["id"]}).json()
    assert previous["digest"] != final["digest"] and final["digest"] == digest
    assert any(line.startswith("+") and "if rows" in line for line in files["diff"])
    assert files["static_reports"][0]["digest"] == digest
    assert {row["verdict"] for row in client.get(url + "/reviews").json()} == {
        "passed",
        "changes_required",
    }
    response = client.get(
        API, params={"min_tokens": 60, "role": "reviewer", "model": "synthetic-fixture"}
    )
    assert response.json()["items"][0]["id"] == identity
    assert client.get(API, params={"min_tokens": 61}).json() == {"items": [], "total": 0}
    with database.session() as db:
        assert db.scalars(select(PendingTester)).one().digest == digest
        assert db.scalars(select(PublicationReview)).first() is None
        assert db.scalars(select(SkillActive)).first() is None
        assert db.scalars(select(ToolExecution)).first() is None


@pytest.mark.parametrize("stop", ["budget", "static", "unchanged"])
def test_pipeline_stops_safely(catalog, stop):
    client, database = catalog
    _, approval = prepare(client, database)
    agent = connect_bridge(client)
    if stop == "budget":
        policy(client, max_jobs=1)
    response = launch(client, approval)
    assert response.status_code == 201, response.text
    url = API + "/" + response.json()["id"]
    tick(client, database)
    first = claim(client, agent)
    complete(client, agent, first, draft(first["payload"], blocked=stop == "static"))
    tick(client, database)
    if stop == "unchanged":
        review = claim(client, agent)
        complete(
            client,
            agent,
            review,
            synthetic_review(review["payload"]["package_digest"], "changes_required"),
        )
        tick(client, database)
        retry = claim(client, agent)
        complete(client, agent, retry, draft(retry["payload"]))
        tick(client, database)
    view = client.get(url).json()
    assert (
        view["error"]
        == {
            "budget": "job_limit_exceeded",
            "static": "static_check_blocked",
            "unchanged": "revision_unchanged",
        }[stop]
    ), view
    assert view["tester_request"] is None
    assert claim(client, agent) is None
    assert len(client.get(url + "/packages").json()) == 1


def test_unavailable_agent_and_source_deletion_block_delivery(catalog):
    client, database = catalog
    source, approval = prepare(client, database)
    url = API + "/" + launch(client, approval).json()["id"]
    tick(client, database)
    assert client.get(url).json()["status"] == "waiting_for_agent"
    agent = connect_bridge(client)
    with database.session.begin() as db:
        db.get_one(PipelineRun, UUID(url.rsplit("/", 1)[-1])).next_probe_at = datetime.now(UTC)
    tick(client, database)
    assert client.get(url).json()["status"] == "queued"
    response = client.delete("/api/v1/scripts/" + source["id"], headers=csrf(client))
    assert response.status_code == 204
    assert claim(client, agent) is None
    assert client.get(url).json()["status"] == "requires_reconsideration"
    assert client.get(url + "/sources").status_code == 409
    [meter] = client.get(url + "/usage").json()["meters"]
    assert meter["usage"] is None and meter["budget_status"] == "released"


def test_builder_failure_does_not_dispatch_a_reviewer(catalog):
    client, database = catalog
    _, approval = prepare(client, database)
    agent = connect_bridge(client)
    url = f"{API}/{launch(client, approval).json()['id']}"
    assert tick(client, database)
    job = claim(client, agent)
    response = client.post(
        f"{AI}/jobs/{job['job_id']}/complete",
        headers=agent[1],
        json={
            **{name: job[name] for name in ("bridge_id", "attempt_id", "lease")},
            "status": "failed",
            "error": "provider_unavailable",
        },
    )
    assert response.status_code == 200 and response.json()["status"] == "failed"
    assert tick(client, database)
    run = client.get(url).json()
    assert run["status"] == "failed" and run["tester_request"] is None
    assert not client.get(url + "/packages").json()
    assert claim(client, agent) is None


@pytest.mark.parametrize("action", ["cancel", "expire", "requirements"])
def test_running_lease_is_never_replayed_after_stopping(catalog, action):
    client, database = catalog
    _, approval = prepare(client, database)
    agent = connect_bridge(client)
    url = API + "/" + launch(client, approval).json()["id"]
    tick(client, database)
    first = claim(client, agent)
    if action == "cancel":
        response = client.post(url + "/cancel", headers=csrf(client))
        assert response.json()["status"] == "cancelled"
    elif action == "requirements":
        response = act(
            client,
            detail(client, approval),
            "request_changes",
            reason="requirements_change",
            requirements={"rules_reviewed": True, "nulls": "Skip missing synthetic values"},
        )
        assert response.status_code == 200, response.text
    else:
        with database.session.begin() as db:
            job = db.get_one(AIJob, UUID(first["job_id"]))
            job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    receipt = complete(client, agent, first, draft(first["payload"]))
    assert receipt["status"] == ("unknown" if action == "expire" else "cancelled")
    tick(client, database)
    assert not client.get(url + "/packages").json()
    assert claim(client, agent) is None
    view = client.get(url).json()
    assert (
        view["status"]
        == {"cancel": "cancelled", "expire": "failed", "requirements": "requires_reconsideration"}[
            action
        ]
    )


def test_synthetic_text_cleanup_uses_separate_same_agent_sessions(catalog):
    client, database = catalog
    _, approval = prepare(
        client,
        database,
        code="def cleanup(rows):\n    return [row.strip() for row in rows]\n",
        description="clean whitespace in text rows",
    )
    agent = connect_bridge(client)
    response = launch(client, approval)
    assert response.status_code == 201, response.text
    url = API + "/" + response.json()["id"]
    tick(client, database)
    first = claim(client, agent)
    complete(client, agent, first, draft(first["payload"], text_cleanup=True))
    tick(client, database)
    review = claim(client, agent)
    complete(client, agent, review, synthetic_review(review["payload"]["package_digest"]))
    tick(client, database)
    assert client.get(url).json()["status"] == "awaiting_testing"
    meters = client.get(url + "/usage").json()["meters"]
    assert len({row["usage"]["session_id"] for row in meters}) == 2


def test_pipeline_permissions_and_current_approval(catalog):
    client, database = catalog
    _, approval = prepare(client, database)
    with database.session.begin() as db:
        owner = db.scalars(select(User)).one()
        db.add(
            User(
                username="synthetic-pipeline-peer",
                role_name="admin",
                password_hash=owner.password_hash,
            )
        )
    with TestClient(create_app(client.app.state.settings)) as peer:
        signed = peer.post(
            "/api/v1/auth/session",
            headers={"X-AgentCore-Request": "1"},
            json={"username": "synthetic-pipeline-peer", "password": PASSWORD},
        )
        assert signed.status_code == 200
        assert launch(peer, approval).status_code == 404
        session_required = create_app(client.app.state.settings)
        with TestClient(session_required) as anonymous:
            assert anonymous.get(API).status_code == 401
        assert act(client, approval, "restore").status_code == 200
        assert launch(client, approval).status_code == 409
        renewed = approve(client, detail(client, approval))
        url = API + "/" + launch(client, renewed).json()["id"]
        assert peer.get(url).status_code == 404
        assert peer.get(url + "/stages").status_code == 404
        assert peer.get(url + "/packages").status_code == 404
        assert peer.post(url + "/cancel", headers=csrf(peer)).status_code == 404
        assert peer.get(API, params={"project": PROJECT}).json()["total"] == 0
