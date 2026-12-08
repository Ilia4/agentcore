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
    return {"left": left, "right": right, "left_keys": ["a"], "right_keys": ["b"], **updates}


def test_join_modes_and_column_name_overlap():
    a = [{"a": 1, "value": 2}, {"a": 2, "value": None}]
    b = [{"b": 1, "value": 7}, {"b": 3, "value": 9}]
    assert run(params(a, b))["rows"] == [{"left": a[0], "right": b[0]}]
    assert run(params(a, b, how="left"))["rows"][-1] == {"left": a[1], "right": None}
    assert run(params(a, b, how="right"))["rows"][-1] == {"left": None, "right": b[1]}
    assert len(run(params(a, b, how="full"))["rows"]) == 3


def test_empty_and_typed_compound_keys():
    assert run(params([], [])) == {"rows": []}
    a = [{"a": True, "country": "X"}, {"a": 1, "country": "X"}]
    b = [{"b": 1, "region": "X"}]
    result = run(params(a, b, left_keys=["a", "country"], right_keys=["b", "region"]))
    assert result["rows"] == [{"left": a[1], "right": b[0]}]


@pytest.mark.parametrize(
    "data",
    [
        params([], [{"b": 1}] * 2),
        params([{"a": None}], []),
        params([{"wrong": 0}], []),
        params([], [], left_keys=["a", "zone"]),
        params([], [{"b": {}}]),
        params([], [], how="cross"),
        params([], [{}] * 301),
    ],
)
def test_bad_input(data):
    with pytest.raises(ValueError):
        run(data)
