from datetime import UTC, datetime, timedelta

import pytest
from test_ai_pipeline import draft
from test_independent_tester import synthetic_answer

from agentcore.api.errors import ApiError
from agentcore.registry.packages import package_digest
from agentcore.testing.harness import all_mandatory_passed, run_suite, values_match
from agentcore.testing.sandbox import (
    REQUIRED_DIAGNOSTICS,
    Environment,
    Observation,
    SandboxLimits,
    Verification,
)
from agentcore.testing.specification import Numeric, TestSuite


def fixture_suite(*, text_cleanup=False, verified=True):
    package = draft(
        {"target_tool_id": "synthetic_example", "target_version": "1.0.0", "approved_rules": {}},
        changed=True,
        text_cleanup=text_cleanup,
    )["files"]
    digest = package_digest(package)
    binding = {"suite_id": "test-only", "tool_version": "1.0.0", "package_digest": digest}
    evidence = {"oracle_status": "verified", "oracle_evidence": "b" * 64} if verified else {}
    cases = [
        {**case, **binding, **evidence, "source": "synthetic_fixture"}
        for case in synthetic_answer(digest, text_cleanup=text_cleanup)["cases"]
    ]
    suite = TestSuite.model_validate(
        {
            **binding,
            "version": 1,
            "requirements_revision": 1,
            "evidence_digest": "c" * 64,
            "required_categories": ["normal", "boundary"],
            "cases": cases,
        }
    )
    return suite, package


class PrescribedSupervisor:
    """Test double with prescribed JSON. No Python candidate or diagnostic is executed."""

    def __init__(self, observations):
        self.observations = iter(observations)
        self.calls = []
        self.environment = Environment(
            sandbox_id="synthetic-test",
            isolation="firecracker-kvm",
            supervisor_version="fixture",
            image_digest="a" * 64,
            configuration_digest="b" * 64,
            limits=SandboxLimits(),
        )

    def execute(self, invocation, stop):
        self.calls.append(invocation.model_dump())
        return next(self.observations)


def fixture_verification(environment):
    now = datetime.now(UTC)
    return Verification(
        environment=environment,
        verification_id="synthetic-test",
        decision="approved",
        verified_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(minutes=1),
        diagnostics=dict.fromkeys(REQUIRED_DIAGNOSTICS, True),
    )


@pytest.mark.parametrize("text_cleanup", [False, True])
def test_harness_judges_structured_observations(text_cleanup):
    suite, package = fixture_suite(text_cleanup=text_cleanup)
    good = [{"cleaned": ["x"]}, {"cleaned": []}] if text_cleanup else [{"median": 2}, {"median": 5}]
    for wrong in [False, True]:
        replies = good if not wrong else [good[0], good[0]]
        backend = PrescribedSupervisor(
            [Observation(status="succeeded", actual=reply) for reply in replies]
        )
        results = run_suite(
            suite,
            suite.digest,
            package,
            mode="isolated",
            backend=backend,
            verification=fixture_verification(backend.environment),
        )
        assert all_mandatory_passed(suite, results) is not wrong
        assert results[-1].error == ("output_mismatch" if wrong else None)
        assert set(backend.calls[0]) == {"package_digest", "source", "parameters", "timeout_ms"}
        assert "assertion" not in backend.calls[0]


@pytest.mark.parametrize(
    "reason",
    ["disabled", "trusted_fixture", "expired", "image", "missing", "unverified", "cancelled"],
)
def test_harness_blocks_execution(reason):
    suite, package = fixture_suite(verified=reason != "unverified")
    backend = PrescribedSupervisor([])
    verification = fixture_verification(backend.environment)
    if reason == "expired":
        verification.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    if reason == "image":
        backend.environment = backend.environment.model_copy(update={"image_digest": "d" * 64})
    if reason == "missing":
        verification.diagnostics.pop("network")
    mode = reason if reason in {"disabled", "trusted_fixture"} else "isolated"
    rows = run_suite(
        suite,
        suite.digest,
        package,
        mode=mode,
        backend=backend,
        verification=verification,
        stop=lambda: reason == "cancelled",
    )
    status = {"unverified": "unverified_oracle", "cancelled": "cancelled"}.get(
        reason, "sandbox_unavailable"
    )
    assert {row.status for row in rows} == {status}
    assert not all_mandatory_passed(suite, rows) and backend.calls == []


def test_harness_rejects_tampering_and_missing_results():
    suite, package = fixture_suite()
    with pytest.raises(ApiError, match="test_suite_integrity_failed"):
        run_suite(suite, "0" * 64, package, mode="disabled")
    with pytest.raises(ApiError, match="package_digest_mismatch"):
        run_suite(suite, suite.digest, {**package, "README.md": "Changed"}, mode="disabled")
    assert not all_mandatory_passed(suite, [])


def test_numeric_comparison_uses_independent_absolute_and_relative_tolerances():
    tolerance = Numeric(comparison="numeric", expected={"x": [0, 100]}, absolute=0.1, relative=0.02)
    assert values_match({"x": [0.1, 102]}, tolerance.expected, tolerance)
    assert not values_match({"x": [0.1001, 102]}, tolerance.expected, tolerance)
    assert not values_match({"x": [False, 100]}, tolerance.expected, tolerance)
