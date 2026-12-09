import pytest
from pydantic import ValidationError

from agentcore.testing.specification import ProposedCase, TestCase, TestSuite


def synthetic_case(**overrides):
    return {
        "test_id": "median-even",
        "name": "Even median",
        "description": "Uses the average of the two central values.",
        "category": "boundary",
        "input": {"values": [2, 4, 6, 8]},
        "assertion": {"comparison": "exact", "expected": {"median": 5}},
        "timeout_ms": 1000,
        "mandatory": True,
        "oracle_method": "formula",
        "oracle_rationale": "(4 + 6) / 2 = 5, calculated by hand.",
        **overrides,
    }


def synthetic_suite(**overrides):
    binding = {"suite_id": "synthetic-median", "tool_version": "0.1.0", "package_digest": "a" * 64}
    return {
        **binding,
        "version": 1,
        "requirements_revision": 1,
        "evidence_digest": "b" * 64,
        "required_categories": ["boundary"],
        "cases": [synthetic_case(**binding, source="tester")],
        **overrides,
    }


def test_digest_and_oracle_revision():
    suite = TestSuite.model_validate(synthetic_suite())
    assert suite.unverified_mandatory == ["median-even"]
    assert TestSuite.model_validate_json(suite.model_dump_json()).digest == suite.digest
    updated = suite.model_dump(mode="json")
    updated["cases"][0].update(oracle_status="verified", oracle_evidence="c" * 64)
    updated.update(version=2, predecessor=suite.digest)
    revision = TestSuite.model_validate(updated)
    assert revision.unverified_mandatory == []
    assert revision.digest != suite.digest
    assert suite.unverified_mandatory == ["median-even"]


@pytest.mark.parametrize(
    "override",
    [
        {"oracle_status": "verified"},
        {"mandatory": 1},
        {"timeout_ms": 31_000},
        {"input": {"value": float("inf")}},
        {"input": {"value": "a" * 8200}},
        {"assertion": {"comparison": "python", "expression": "x + 1"}},
        {"assertion": {"comparison": "numeric", "expected": {"median": 5}}},
        {"assertion": {"comparison": "error", "expected_error": "execution_timeout"}},
    ],
)
def test_rejects_untrusted_proposals(override):
    with pytest.raises(ValidationError):
        ProposedCase.model_validate(synthetic_case(**override))


def test_builder_cannot_certify_or_satisfy_independent_coverage():
    data = synthetic_suite()
    case = data["cases"][0]
    case.update(source="builder", oracle_status="verified", oracle_evidence="c" * 64)
    with pytest.raises(ValidationError, match="not independent"):
        TestCase.model_validate(case)
    case.update(oracle_status="unverified", oracle_evidence=None)
    with pytest.raises(ValidationError, match="independent mandatory"):
        TestSuite.model_validate(data)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("package_digest", "d" * 64),
        ("tool_version", "0.1.1"),
        ("suite_id", "wrong-suite"),
    ],
)
def test_cases_bound_to_exact_suite(field, value):
    data = synthetic_suite()
    data["cases"][0][field] = value
    with pytest.raises(ValidationError, match="binding"):
        TestSuite.model_validate(data)
