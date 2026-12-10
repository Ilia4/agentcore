from collections import deque
from typing import Literal

from pydantic import Field

from agentcore.evaluation.adapters import ToolEvent, TurnResult
from agentcore.evaluation.contracts import TaskInput
from agentcore.registry.manifest import StrictModel, validate_payload
from agentcore.testing.harness import invariant_holds, values_match
from agentcore.testing.specification import ExpectedError, Invariants, Numeric, Object

ResultStatus = Literal[
    "correct",
    "incorrect",
    "partial",
    "not_evaluated",
    "timeout",
    "cancelled",
    "model_error",
    "tool_error",
    "infrastructure_error",
    "invalid_output",
]
VERSION = "evaluation-v1"


class Assessment(StrictModel):
    status: ResultStatus
    evaluator: str = VERSION
    oracle_version: str
    checks_passed: int = Field(default=0, ge=0)
    checks_total: int = Field(default=0, ge=0)
    reason: str | None = None
    tool_trace: tuple[ToolEvent, ...] | None = Field(default=None, max_length=128, strict=False)


class ReviewInput(StrictModel):
    rubric_version: str = Field(min_length=1, max_length=96)
    status: Literal["correct", "incorrect", "partial", "not_evaluated"]
    comment: str = Field(min_length=1, max_length=1000)


def collection_matches(actual: list, expected: list, tolerance: Numeric | None) -> int:
    """Maximum matching preserves multiplicity, including overlapping tolerances."""
    candidates = [
        [index for index, value in enumerate(actual) if values_match(value, target, tolerance)]
        for target in expected
    ]
    matched: dict[int, int] = {}
    for start in range(len(expected)):
        pending = deque([start])
        previous: dict[int, int] = {}
        path: dict[int, int] = {}
        seen = {start}
        while pending:
            target_index = pending.popleft()
            for actual_index in candidates[target_index]:
                if actual_index in previous:
                    continue
                previous[actual_index] = target_index
                incumbent = matched.get(actual_index)
                if incumbent is None:
                    while True:
                        target = previous[actual_index]
                        matched[actual_index] = target
                        if target == start:
                            break
                        actual_index = path[target]
                    pending.clear()
                    break
                if incumbent not in seen:
                    seen.add(incumbent)
                    path[incumbent] = actual_index
                    pending.append(incumbent)
    return len(matched)


def grade(task: TaskInput, output: Object) -> tuple[int, int]:
    oracle = task.assertion
    if isinstance(oracle, ExpectedError):
        return int(output == {"error": oracle.expected_error}), 1
    if isinstance(oracle, Invariants):
        return sum(invariant_holds(rule, output) for rule in oracle.invariants), len(
            oracle.invariants
        )
    expected = oracle.expected
    tolerance = oracle if isinstance(oracle, Numeric) else None
    passed, total = 0, len(output.keys() - expected.keys())
    for field, value in expected.items():
        actual = output.get(field)
        if field in task.unordered_fields and isinstance(value, list) and isinstance(actual, list):
            count = max(len(value), len(actual))
            if count > 600:
                raise ValueError("Collection exceeds evaluation limit.")
            passed += collection_matches(actual, value, tolerance) if count else 1
            total += max(1, count)
        else:
            total += 1
            passed += int(field in output and values_match(actual, value, tolerance))
    if not output and not expected:
        return 1, 1
    return passed, total


def evaluate(task: TaskInput, turn: TurnResult) -> Assessment:
    version = task.oracle_version
    if turn.outcome != "completed":
        return Assessment(status=turn.outcome, oracle_version=version)
    actual = turn.output
    if actual is None or any(field not in actual for field in task.required_fields):
        return Assessment(status="invalid_output", oracle_version=version, reason="required_fields")
    if any(field not in actual or actual[field] != unit for field, unit in task.units.items()):
        return Assessment(status="incorrect", oracle_version=version, reason="units")
    try:
        if task.output_schema is not None:
            validate_payload(task.output_schema, actual)
        correct, total = grade(task, actual)
    except ValueError:
        return Assessment(status="invalid_output", oracle_version=version, reason="output_contract")
    status: ResultStatus = "correct" if correct == total else "partial" if correct else "incorrect"
    return Assessment(
        status=status, oracle_version=version, checks_passed=correct, checks_total=total
    )
