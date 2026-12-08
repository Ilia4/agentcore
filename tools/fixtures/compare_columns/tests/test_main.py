"""Tests for the checked-in, hand-written synthetic tool."""

from pathlib import Path
from runpy import run_path

import pytest

from agentcore.registry.manifest import Manifest, validate_payload

ROOT = Path(__file__).resolve().parents[1]
run = run_path(str(ROOT / "main.py"))["run"]


def test_manifest_examples():
    manifest = Manifest.model_validate_json((ROOT / "manifest.json").read_bytes())
    for example in manifest.examples:
        validate_payload(manifest.input_schema, example.input)
        result = run(example.input)
        validate_payload(manifest.output_schema, result)
        assert result == example.output


def params(left, right, **updates):
    return {
        "left": left,
        "right": right,
        "keys": ["id"],
        "left_value": "value",
        "right_value": "value",
        **updates,
    }


def test_tolerance_is_inclusive_and_unrounded():
    a = [{"id": "A", "value": 10}, {"id": "B", "value": 10}]
    b = [{"id": "A", "value": 10.05}, {"id": "B", "value": 10.05001}]
    result = run(params(a, b, tolerance=0.05))["comparisons"]
    assert [row["status"] for row in result] == ["match", "mismatch"]
    assert [row["difference"] for row in result] == ["0.05", "0.05001"]


def test_empty_unpaired_and_type_sensitive_comparison():
    assert run(params([], [])) == {"comparisons": []}
    a = [{"id": 1, "value": None}, {"id": 2, "value": True}, {"id": 3, "value": "a"}]
    b = [{"id": 1, "value": None}, {"id": 2, "value": 1}, {"id": 4, "value": "b"}]
    assert [row["status"] for row in run(params(a, b))["comparisons"]] == [
        "match",
        "mismatch",
        "left_only",
        "right_only",
    ]


@pytest.mark.parametrize(
    "data",
    [
        params([{"id": 1, "value": 2}] * 2, []),
        params([{"id": None, "value": 0}], []),
        params([], [{"id": 1}]),
        params([], [], tolerance=-1),
        params([], [], tolerance=True),
        params([], [], tolerance=float("nan")),
        params([{"id": 4, "value": []}], []),
    ],
)
def test_bad_input(data):
    with pytest.raises(ValueError):
        run(data)
