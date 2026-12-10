import pytest
from tests.evaluation_benchmarks import packs

from agentcore.evaluation.adapters import TurnResult
from agentcore.evaluation.evaluator import evaluate
from agentcore.testing.specification import Numeric


def test_evaluator_checks_unordered_rows_and_detects_improper_multiplicity():
    task = next(item for item in packs()[1].tasks if item.task_key == "full-three-memberships")
    reference = task.assertion.expected["rows"]
    assert (
        evaluate(task, TurnResult(outcome="completed", output={"rows": reference[::-1]})).status
        == "correct"
    )
    assert (
        evaluate(task, TurnResult(outcome="completed", output={"rows": reference[:-1]})).status
        == "partial"
    )
    assert (
        evaluate(
            task, TurnResult(outcome="completed", output={"rows": [reference[0]] * 3})
        ).checks_passed
        == 1
    )
    assert evaluate(task, TurnResult(outcome="completed", output={})).status == "invalid_output"
    assert evaluate(task, TurnResult(outcome="timeout")).status == "timeout"


@pytest.mark.parametrize(
    "values, unit, expected",
    [
        ([2.1, 0.9], "kg", "correct"),
        ([3.2, 0.9], "kg", "partial"),
        ([2.1, 0.9], "g", "incorrect"),
        ([3, 5], "kg", "partial"),
    ],
)
def test_evaluation_checks_units_and_overlapping_numeric_tolerance(values, unit, expected):
    sample = packs()[0].tasks[0]
    task = sample.model_copy(
        update={
            "assertion": Numeric(
                comparison="numeric", expected={"values": [1.5, 2.4], "unit": "kg"}, absolute=0.61
            ),
            "units": {"unit": "kg"},
            "required_fields": ["values", "unit"],
            "unordered_fields": ["values"],
        }
    )
    result = evaluate(
        task, TurnResult(outcome="completed", output={"values": values, "unit": unit})
    )
    assert result.status == expected


def test_expected_error_requires_explicit_structured_result():
    task = next(item for item in packs()[1].tasks if item.task_key == "duplicate-left-rejected")
    assert (
        evaluate(task, TurnResult(outcome="completed", output={"error": "domain_error"})).status
        == "correct"
    )
    assert (
        evaluate(
            task, TurnResult(outcome="completed", output={"error": "invalid_parameters"})
        ).status
        == "incorrect"
    )
    assert evaluate(task, TurnResult(outcome="invalid_output")).status == "invalid_output"
