from uuid import UUID

import pytest
from test_ai_pipeline import claim, complete, draft, tick
from test_ai_reviewer import synthetic_review
from test_independent_tester import reviewed_draft, synthetic_answer
from test_patterns_groups import csrf
from test_scripts_api import catalog as catalog
from test_testing_harness import fixture_suite
from test_testing_storage import TESTING, confirm_suite

from agentcore.pipeline.models import PipelineRun
from agentcore.pipeline.service import revision, schedule_tick
from agentcore.testing.harness import CaseResult, matches
from agentcore.testing.regression import revision_feedback
from agentcore.testing.specification import Exact, TestCase


@pytest.mark.parametrize(
    ("inputs", "expected", "incorrect"),
    [
        ([2, 4, 6, 8], 5, 6),
        ([], None, 0),
        ([1, 1, 9], 1, 5),
        ([-10, -5, -2], -5, 5),
        ([9, 1, 5], 5, 1),
        ([0, 3, None], 1.5, 0),
    ],
)
def test_synthetic_median_mutations(inputs, expected, incorrect):
    suite, _ = fixture_suite()
    case = suite.cases[0].model_copy(
        update={
            "input": {"rows": inputs},
            "assertion": Exact(comparison="exact", expected={"median": expected}),
        }
    )
    assert matches(case, {"median": expected})
    assert not matches(case, {"median": incorrect})


@pytest.mark.parametrize(
    ("values", "expected", "incorrect"),
    [
        (["  x "], ["x"], ["  x "]),
        ([" x  y "], ["x  y"], ["xy"]),
        ([""], [""], []),
        ([" b ", " a "], ["b", "a"], ["a", "b"]),
        (["\u2003Ж\u2003"], ["Ж"], ["\u2003Ж\u2003"]),
    ],
)
def test_synthetic_cleanup_mutations(values, expected, incorrect):
    suite, _ = fixture_suite(text_cleanup=True)
    case = suite.cases[0].model_copy(
        update={
            "input": {"rows": values},
            "assertion": Exact(comparison="exact", expected={"cleaned": expected}),
        }
    )
    assert matches(case, {"cleaned": expected})
    assert not matches(case, {"cleaned": incorrect})


def test_f25_checks_result_of_distinct_filtering_rules():
    suite, _ = fixture_suite()
    rows = [
        {"status": "completed", "qty": 5},
        {"status": "cancelled", "qty": 2},
        {"status": "returned", "qty": 3},
    ]
    case = TestCase.model_validate(
        {
            **suite.cases[0].model_dump(mode="json"),
            "input": {"rows": rows},
            "category": "business_rules",
            "assertion": {"comparison": "exact", "expected": {"quantity": 7}},
        }
    )
    assert matches(case, {"quantity": 7})  # Independently calculated 5 + 2, excluding returns.
    assert not matches(
        case, {"quantity": 8}
    )  # The same operation accidentally excludes cancellations.


def test_only_functional_failure_gets_feedback_without_closed_oracles():
    suite, _ = fixture_suite()
    row = CaseResult(
        test_id="normal",
        status="failed",
        actual={"median": 10},
        executed=True,
        error="output_mismatch",
    )
    assert revision_feedback(suite, [row]) == [{"code": "output_mismatch", "category": "normal"}]
    for status in ["timeout", "infrastructure_error", "resource_limit", "cancelled"]:
        assert revision_feedback(suite, [row.model_copy(update={"status": status})]) == []


def test_new_reviewed_version_preserves_required_tests_but_not_results(catalog):
    client, db = catalog
    bridge, url, first_digest = reviewed_draft(client, db)
    tester = claim(client, bridge)
    complete(client, bridge, tester, synthetic_answer(first_digest))
    tick(client, db)
    row = client.get(TESTING + "/suites").json()["items"][0]
    bounded_normal = {
        **synthetic_answer(first_digest)["cases"][0],
        "test_id": "shorter-deadline",
        "timeout_ms": 300,
    }
    new_revision = client.post(
        TESTING + "/suites/" + row["id"] + "/revisions",
        headers=csrf(client),
        json={"expected_suite_digest": row["digest"], "case": bounded_normal},
    )
    assert new_revision.status_code == 201, new_revision.text
    old = confirm_suite(client, new_revision.json())
    # Internal synthetic trigger exercises the existing Builder path without falsifying a test run.
    with db.session.begin() as session:
        pipe = session.get_one(PipelineRun, UUID(url.rsplit("/", 1)[-1]))
        revision(session, pipe, "synthetic_regression_exercise")
        schedule_tick(session, pipe, "synthetic-regression-exercise")
    tick(client, db)
    builder = claim(client, bridge)
    payload = draft(builder["payload"], changed=True)
    payload["files"]["README.md"] += "\nSynthetic second implementation."
    complete(client, bridge, builder, payload)
    tick(client, db)
    reviewer = claim(client, bridge)
    digest = reviewer["payload"]["package_digest"]
    assert digest != first_digest
    complete(client, bridge, reviewer, synthetic_review(digest))
    tick(client, db)
    tester = claim(client, bridge)
    complete(client, bridge, tester, synthetic_answer(digest))
    tick(client, db)
    suites = client.get(TESTING + "/suites").json()["items"]
    result = next(item for item in suites if item["package_digest"] == digest)
    latest = client.get(TESTING + "/suites/" + result["id"]).json()
    inherited = [case for case in latest["suite"]["cases"] if case["source"] == "regression"]
    assert len(inherited) == 3
    assert {case["timeout_ms"] for case in inherited if case["category"] == "normal"} == {300, 1000}
    assert all(
        case["predecessor"] == old["digest"] and case["oracle_status"] == "verified"
        for case in inherited
    )
    assert all(case["package_digest"] == digest for case in inherited)
    assert client.get(TESTING + "/runs").json()["items"] == []
