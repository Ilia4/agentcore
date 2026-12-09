from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, cast

from pydantic import Field, JsonValue, ValidationError

from agentcore.api.errors import ApiError
from agentcore.builder.context import safe_text
from agentcore.registry.manifest import StrictModel, bounded_json, validate_payload
from agentcore.registry.packages import CheckedPackage, check_package
from agentcore.testing.sandbox import Invocation, Mode, SandboxBackend, Verification
from agentcore.testing.specification import (
    Exact,
    ExpectedError,
    Invariant,
    Invariants,
    Numeric,
    Object,
    TestCase,
    TestSuite,
    content_digest,
)

HARNESS_VERSION = "agentcore-harness-v1"
Outcome = Literal[
    "queued",
    "running",
    "passed",
    "failed",
    "timeout",
    "resource_limit",
    "skipped",
    "cancelled",
    "not_run",
    "unverified_oracle",
    "infrastructure_error",
    "sandbox_unavailable",
]


class CaseResult(StrictModel):
    test_id: str
    status: Outcome
    executed: bool = False
    actual: Object | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    cpu_ms: int | None = Field(default=None, ge=0)
    peak_memory_bytes: int | None = Field(default=None, ge=0)
    error: str | None = None


def values_match(actual: JsonValue, expected: JsonValue, tolerance: Numeric | None = None) -> bool:
    if type(actual) in (float, int) and type(expected) in (float, int):
        if tolerance is None:
            return actual == expected
        left, right = Decimal(str(actual)), Decimal(str(expected))
        limit = max(Decimal(str(tolerance.absolute)), abs(right) * Decimal(str(tolerance.relative)))
        return abs(left - right) <= limit
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            values_match(actual[key], element, tolerance) for key, element in expected.items()
        )
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(
            values_match(left_item, right_item, tolerance)
            for left_item, right_item in zip(actual, expected, strict=True)
        )
    return type(actual) is type(expected) and actual == expected


def invariant_holds(rule: Invariant, actual: Object) -> bool:
    if rule.field not in actual:
        return False
    value = actual[rule.field]
    match rule.rule:
        case "is_null":
            return value is None
        case "non_negative":
            return isinstance(value, (float, int)) and not isinstance(value, bool) and value >= 0
        case "non_empty":
            return isinstance(value, (str, list, dict)) and bool(value)
        case "unique_items":
            return isinstance(value, list) and len(
                {content_digest({"value": item}) for item in value}
            ) == len(value)
        case "sorted_ascending":
            if not isinstance(value, list):
                return False
            if all(isinstance(item, str) for item in value):
                return value == sorted(cast(list[str], value))
            if all(type(item) in (int, float) for item in value):
                return value == sorted(cast(list[int | float], value))
            return False


def matches(case: TestCase, actual: Object) -> bool:
    assertion = case.assertion
    if isinstance(assertion, Invariants):
        return all(invariant_holds(rule, actual) for rule in assertion.invariants)
    if isinstance(assertion, (Exact, Numeric)):
        return values_match(
            actual, assertion.expected, assertion if isinstance(assertion, Numeric) else None
        )
    return False


def run_suite(
    suite: TestSuite,
    expected_suite_digest: str,
    package: dict[str, str],
    *,
    mode: Mode,
    backend: SandboxBackend | None = None,
    verification: Verification | None = None,
    stop: Callable[[], bool] = lambda: False,
) -> list[CaseResult]:
    if suite.digest != expected_suite_digest:
        raise ApiError(409, "test_suite_integrity_failed", "Test suite digest does not match.")
    checked = check_package(package, suite.package_digest)
    if checked.manifest.version != suite.tool_version:
        raise ApiError(
            409, "test_package_version_changed", "Tool version does not match the test suite."
        )
    if checked.manifest.dependencies or checked.manifest.required_permissions:
        raise ApiError(
            409, "sandbox_contract_denied", "The tool requests unsupported capabilities."
        )
    unverified = set(suite.unverified_mandatory)
    results: list[CaseResult] = []
    for case in suite.cases:
        test_id = case.test_id
        if stop():
            results.append(CaseResult(test_id=test_id, status="cancelled"))
        elif case.oracle_status != "verified":
            results.append(CaseResult(test_id=test_id, status="unverified_oracle"))
        elif unverified:
            results.append(CaseResult(test_id=test_id, status="not_run"))
        elif (
            mode != "isolated"
            or backend is None
            or verification is None
            or not verification.permits(backend.environment, datetime.now(UTC))
        ):
            results.append(CaseResult(test_id=test_id, status="sandbox_unavailable"))
        else:
            results.append(run_case(case, checked, backend, stop))
    return results


def run_case(
    case: TestCase, package: CheckedPackage, backend: SandboxBackend, stop: Callable[[], bool]
) -> CaseResult:
    test_id = case.test_id
    limits = backend.environment.limits
    try:
        validate_payload(package.manifest.input_schema, case.input)
    except ValueError:
        expected = (
            isinstance(case.assertion, ExpectedError)
            and case.assertion.expected_error == "invalid_parameters"
        )
        return CaseResult(
            test_id=test_id, status="passed" if expected else "failed", error="invalid_parameters"
        )
    try:
        bounded_json(case.input, max_bytes=limits.input_bytes, nodes=1000, depth=16)
    except ValueError:
        return CaseResult(test_id=test_id, status="resource_limit", error="input_limit")
    try:
        observation = backend.execute(
            Invocation(
                package_digest=package.digest,
                source=package.files["main.py"],
                parameters=case.input,
                timeout_ms=min(
                    case.timeout_ms, limits.time_ms, package.manifest.resource_limits.timeout_ms
                ),
            ),
            stop,
        )
    except (OSError, TimeoutError, ValidationError):
        return CaseResult(test_id=test_id, status="infrastructure_error", error="supervisor_error")
    if stop():
        return CaseResult(test_id=test_id, status="cancelled", executed=True)
    status: Outcome
    actual = None
    error: str | None = None
    if observation.status == "succeeded":
        try:
            bounded_json(observation.actual, max_bytes=limits.output_bytes, nodes=3500, depth=20)
            validate_payload(package.manifest.output_schema, observation.actual)
            if observation.actual is None:
                raise ValueError("An object result is required.")
            safe_text(str(observation.actual))
            actual = observation.actual
            status = "passed" if matches(case, actual) else "failed"
            error = "output_mismatch" if status == "failed" else None
        except (ApiError, ValueError):
            status, error = "failed", "invalid_output"
    elif observation.status == "domain_error":
        expected = (
            isinstance(case.assertion, ExpectedError)
            and case.assertion.expected_error == "domain_error"
        )
        status, error = ("passed" if expected else "failed"), "domain_error"
    else:
        status = observation.status
        error = status
    return CaseResult(
        test_id=test_id,
        status=status,
        executed=True,
        actual=actual,
        error=error,
        duration_ms=observation.duration_ms,
        cpu_ms=observation.cpu_ms,
        peak_memory_bytes=observation.peak_memory_bytes,
    )


def all_mandatory_passed(suite: TestSuite, results: list[CaseResult]) -> bool:
    by_id = {result.test_id: result for result in results}
    return (
        not suite.unverified_mandatory
        and len(results) == len(by_id) == len(suite.cases)
        and by_id.keys() == {case.test_id for case in suite.cases}
        and all(by_id[case.test_id].status == "passed" for case in suite.cases if case.mandatory)
        and any(by_id[case.test_id].executed for case in suite.cases if case.mandatory)
    )
