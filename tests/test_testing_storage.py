from uuid import UUID, uuid4

from sqlalchemy import select
from test_ai_pipeline import claim, complete, tick
from test_independent_tester import reviewed_draft, synthetic_answer
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog

from agentcore.testing.models import (
    CaseRecord,
    OracleEvidence,
    ResultRecord,
    RunRecord,
    SuiteRecord,
)

TESTING = "/api/v1/testing"


def create_suite(client, db):
    bridge, _, digest = reviewed_draft(client, db)
    tester = claim(client, bridge)
    complete(client, bridge, tester, synthetic_answer(digest))
    tick(client, db)
    row = client.get(TESTING + "/suites").json()["items"][0]
    return client.get(TESTING + "/suites/" + row["id"]).json()


def confirm_suite(client, suite):
    for case in suite["suite"]["cases"]:
        response = client.post(
            TESTING + "/cases/" + suite["case_ids"][case["test_id"]] + "/confirm-oracle",
            headers=csrf(client),
            json={
                "expected_suite_digest": suite["digest"],
                "rationale": "Calculated independently by hand using synthetic values.",
            },
        )
        assert response.status_code == 201, response.text
        suite = response.json()
    return suite


def queue(client, suite, request_key=None):
    return client.post(
        TESTING + "/runs",
        headers=csrf(client),
        json={
            "suite_id": suite["id"],
            "expected_suite_digest": suite["digest"],
            "request_key": request_key or str(uuid4()),
        },
    )


def test_current_suite_and_reports_are_digest_bound(catalog):
    client, db = catalog
    original = create_suite(client, db)
    assert original["unverified_count"] == 2
    run = queue(client, original).json()
    assert run["status"] == "queued" and run["started_at"] is None
    tick(client, db)
    blocked = client.get(TESTING + "/runs/" + run["id"]).json()
    assert blocked["status"] == "unverified_oracle" and blocked["passed"] == 0
    assert blocked["line_coverage"] is None and blocked["started_at"] is None
    revised = confirm_suite(client, original)
    assert revised["version"] == 3 and revised["digest"] != original["digest"]
    assert client.get(TESTING + "/suites/" + original["id"]).json()["unverified_count"] == 2
    assert queue(client, original).status_code == 409
    assert revised["unverified_count"] == 0
    queued = queue(client, revised, "same-delivery")
    assert queued.status_code == 202, queued.text
    planned = queued.json()
    assert queue(client, revised, "same-delivery").json()["id"] == planned["id"]
    assert queue(client, revised).status_code == 409
    tick(client, db)
    outcome = client.get(TESTING + "/runs/" + planned["id"]).json()
    assert outcome["status"] == "sandbox_unavailable" and outcome["passed"] == 0
    assert outcome["report_digest"] and outcome["started_at"] is None
    assert outcome["peak_memory_bytes"] is None and outcome["reason"] == "execution_disabled"
    cases = client.get(TESTING + "/runs/" + planned["id"] + "/results").json()
    assert all(line["status"] == "sandbox_unavailable" and not line["executed"] for line in cases)
    assert (
        client.get(TESTING + "/suites", params={"project": "synthetic-other"}).json()["total"] == 0
    )
    with db.session() as session:
        assert len(session.scalars(select(SuiteRecord)).all()) == 3
        assert len(session.scalars(select(OracleEvidence)).all()) == 2
        assert len(session.scalars(select(ResultRecord)).all()) == 4
        assert len(session.scalars(select(CaseRecord)).all()) == 6


def test_cancel_is_fenced_and_requires_csrf(catalog):
    client, db = catalog
    suite = create_suite(client, db)
    record = queue(client, suite).json()
    sandbox = client.get("/api/v1/admin/sandbox/backends")
    assert sandbox.status_code == 200 and sandbox.json()["queued"] == 1
    assert sandbox.json()["available"] is False and sandbox.json()["active"] == 0
    endpoint = TESTING + "/runs/" + record["id"] + "/cancel"
    assert client.post(endpoint).status_code == 403
    cancelled = client.post(endpoint, headers=csrf(client)).json()
    assert cancelled["status"] == "cancelled" and cancelled["passed"] == 0
    tick(client, db)
    with db.session() as session:
        persisted = session.get_one(RunRecord, UUID(record["id"]))
        assert (
            persisted.status == "cancelled"
            and persisted.report_digest == cancelled["report_digest"]
        )
