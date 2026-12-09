from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select
from test_ai_bridge import ADMIN
from test_ai_pipeline import claim, complete, tick
from test_independent_tester import reviewed_draft, synthetic_answer
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog
from test_testing_harness import PrescribedSupervisor, fixture_suite, fixture_verification
from test_testing_storage import TESTING, confirm_suite, create_suite, queue

from agentcore.db.models import Script
from agentcore.testing.harness import all_mandatory_passed, run_suite
from agentcore.testing.models import CaseRecord, OracleEvidence, ResultRecord
from agentcore.testing.sandbox import Observation


@pytest.mark.parametrize("mutation", ["digest", "unexpected_authority", "duplicate", "bad_output"])
def test_tester_output_cannot_change_binding_or_claim_authority(catalog, mutation):
    client, database = catalog
    agent, url, digest = reviewed_draft(client, database)
    tester = claim(client, agent)
    answer = synthetic_answer(digest)
    if mutation == "digest":
        answer["package_digest"] = "0" * 64
    elif mutation == "unexpected_authority":
        answer["cases"][0]["oracle_status"] = "verified"
    elif mutation == "duplicate":
        answer["cases"][1]["test_id"] = answer["cases"][0]["test_id"]
    else:
        answer["cases"][0]["assertion"]["expected"] = {"foreign_schema": True}
    complete(client, agent, tester, answer)
    tick(client, database)
    pipeline = client.get(url).json()
    assert (pipeline["status"], pipeline["error"]) == ("failed", "tester_result_invalid")
    assert client.get(TESTING + "/suites").json()["items"] == []


def test_expired_source_invalidates_tester_claim(catalog):
    client, database = catalog
    agent, url, _ = reviewed_draft(client, database)
    with database.session.begin() as db:
        for source in db.scalars(select(Script)):
            source.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert claim(client, agent) is None
    assert client.get(url).json()["status"] == "requires_reconsideration"
    assert client.get(TESTING + "/suites").json()["total"] == 0


def test_removing_role_assignment_discards_running_tester_answer(catalog):
    client, database = catalog
    agent, url, digest = reviewed_draft(client, database)
    job = claim(client, agent)
    removed = client.post(
        ADMIN + "/assignments",
        headers=csrf(client),
        json={"bridge_id": agent[0]["id"], "role": "tester", "assigned": False},
    )
    assert removed.status_code == 200
    receipt = complete(client, agent, job, synthetic_answer(digest))
    assert receipt["status"] == "cancelled"
    assert client.get(url).json()["status"] == "requires_reconsideration"
    assert client.get(TESTING + "/suites").json()["total"] == 0


@pytest.mark.parametrize("tamper", ["suite", "oracle"])
def test_worker_detects_test_integrity_changes_after_queuing(catalog, tamper):
    client, database = catalog
    suite = confirm_suite(client, create_suite(client, database))
    run = queue(client, suite).json()
    with database.session.begin() as db:
        if tamper == "suite":
            definition = db.get_one(CaseRecord, UUID(suite["case_ids"]["normal"]))
            definition.definition = {**definition.definition, "input": {"rows": [99]}}
        else:
            evidence = db.scalars(select(OracleEvidence)).first()
            evidence.details = {**evidence.details, "rationale": "Synthetic tampering fixture"}
    tick(client, database)
    stopped = client.get(TESTING + "/runs/" + run["id"]).json()
    assert stopped["status"] == "infrastructure_error" and stopped["started_at"] is None
    assert stopped["reason"] in {"test_suite_integrity_failed", "test_oracle_integrity_failed"}
    with database.session() as db:
        assert db.scalars(select(ResultRecord)).first() is None


@pytest.mark.parametrize(
    ("observation", "expected"),
    [
        (Observation(status="timeout"), "timeout"),
        (Observation(status="resource_limit"), "resource_limit"),
        (Observation(status="infrastructure_error"), "infrastructure_error"),
        (Observation(status="succeeded", actual={"status": "passed"}), "failed"),
        (Observation(status="succeeded"), "failed"),
    ],
)
def test_harness_uses_observations_instead_of_candidate_status(observation, expected):
    suite, package = fixture_suite()
    backend = PrescribedSupervisor(
        [Observation(status="succeeded", actual={"median": 2}), observation]
    )
    results = run_suite(
        suite,
        suite.digest,
        package,
        mode="isolated",
        backend=backend,
        verification=fixture_verification(backend.environment),
    )
    assert results[-1].status == expected
    assert not all_mandatory_passed(suite, results)


def test_synthetic_suite_and_sandbox_need_authenticated_browser_session(catalog):
    from fastapi.testclient import TestClient

    client, database = catalog
    suite = create_suite(client, database)
    with TestClient(client.app) as stranger:
        assert stranger.get(TESTING + "/suites/" + suite["id"]).status_code == 401
        assert stranger.get("/api/v1/admin/sandbox/backends").status_code == 401
