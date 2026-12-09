import pytest
from sqlalchemy import select
from test_ai_bridge import AI, connect_bridge
from test_ai_budget import policy
from test_ai_pipeline import API, claim, complete, draft, launch, prepare, tick
from test_ai_reviewer import synthetic_review
from test_scripts_api import catalog as catalog
from test_scripts_api import enroll
from test_testing_specification import synthetic_case

from agentcore.compute.models import ToolExecution
from agentcore.pipeline.models import TesterRequest as Handoff
from agentcore.registry.models import SkillActive
from agentcore.testing.specification import TestSuite


def reviewed_draft(client, database, *, text_cleanup=False, max_jobs=None):
    kwargs = {}
    if text_cleanup:
        kwargs = {
            "code": "def cleanup(rows):\n    return [row.strip() for row in rows]\n",
            "description": "clean whitespace in text rows",
        }
    _, approval = prepare(client, database, **kwargs)
    agent = connect_bridge(client, roles=["builder", "reviewer", "tester"])
    if max_jobs is not None:
        policy(client, max_jobs=max_jobs)
    response = launch(client, approval)
    assert response.status_code == 201, response.text
    url = API + "/" + response.json()["id"]
    tick(client, database)
    builder = claim(client, agent)
    complete(
        client, agent, builder, draft(builder["payload"], changed=True, text_cleanup=text_cleanup)
    )
    tick(client, database)
    reviewer = claim(client, agent)
    digest = reviewer["payload"]["package_digest"]
    complete(client, agent, reviewer, synthetic_review(digest))
    tick(client, database)
    return agent, url, digest


def synthetic_answer(digest, *, text_cleanup=False):
    normal = {"input": {"rows": [1, 2, 3]}, "expected": {"median": 2}}
    boundary = {"input": {"rows": [2, 4, 6, 8]}, "expected": {"median": 5}}
    if text_cleanup:
        normal = {"input": {"rows": [" x "]}, "expected": {"cleaned": ["x"]}}
        boundary = {"input": {"rows": []}, "expected": {"cleaned": []}}
    return {
        "package_digest": digest,
        "cases": [
            synthetic_case(
                test_id=category,
                category=category,
                input=data["input"],
                assertion={"comparison": "exact", "expected": data["expected"]},
                oracle_method="manual",
                oracle_rationale="Synthetic expected value derived by hand.",
            )
            for category, data in [("normal", normal), ("boundary", boundary)]
        ],
    }


@pytest.mark.parametrize("text_cleanup", [False, True])
def test_tester_proposes_unverified_suite_in_independent_session(catalog, text_cleanup):
    client, database = catalog
    agent, url, digest = reviewed_draft(client, database, text_cleanup=text_cleanup)
    tester = claim(client, agent)
    assert tester["role"] == "tester"
    assert tester["payload"]["package_digest"] == digest
    assert (
        not {"sources", "package", "review_findings", "static_assessment"}
        & tester["payload"].keys()
    )
    assert claim(client, agent) is None
    proposed = synthetic_answer(digest, text_cleanup=text_cleanup)
    complete(client, agent, tester, proposed)
    tick(client, database)
    complete(client, agent, tester, proposed)
    assert client.get(url).json()["status"] == "awaiting_oracle_confirmation"
    usage = client.get(url + "/usage").json()
    assert usage["observed_tokens"] == 45
    assert len({meter["usage"]["session_id"] for meter in usage["meters"]}) == 3
    with database.session() as db:
        row = db.scalars(select(Handoff)).one()
        suite = TestSuite.model_validate(row.proposed_suite)
        assert suite.package_digest == digest
        assert suite.unverified_mandatory == ["normal", "boundary"]
        assert db.scalars(select(ToolExecution)).first() is None
        assert db.scalars(select(SkillActive)).first() is None


def test_tester_uses_same_budget_and_connector_cannot_claim(catalog):
    client, database = catalog
    agent, url, _ = reviewed_draft(client, database, max_jobs=2)
    assert claim(client, agent) is None
    view = client.get(url).json()
    assert (view["status"], view["error"]) == ("failed", "job_limit_exceeded")
    connector = enroll(client, "synthetic-bridge", ["events:write"])
    response = client.post(
        AI + "/jobs/claim", headers=connector, json={"bridge_id": agent[0]["id"]}
    )
    assert response.status_code == 403
