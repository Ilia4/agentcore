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


def params(rows, **updates):
    return {
        "rows": rows,
        "group_by": ["item"],
        "value_column": "qty",
        "operation": "sum",
        **updates,
    }


def test_group_filter_and_multiple_inputs():
    rows = [
        {"item": "A", "qty": 2, "zone": "east"},
        {"item": "A", "qty": 3, "zone": "west"},
        {"item": "B", "qty": 7, "zone": "west"},
    ]
    filtered = run(params(rows, filters=[{"column": "zone", "equals": "west"}]))
    assert [group["value"] for group in filtered["groups"]] == ["3.00", "7.00"]
    assert (
        run({"rows": [{"cost": 2}, {"cost": 7}], "value_column": "cost", "operation": "mean"})[
            "groups"
        ][0]["value"]
        == "4.50"
    )


def test_null_zero_and_rounding_boundary():
    assert run(params([])) == {"groups": []}
    assert run(params([{"item": None, "qty": None}]))["groups"][0]["value"] is None
    assert run(params([{"item": None, "qty": None}], operation="count"))["groups"][0]["value"] == 0
    assert run(params([{"item": "A", "qty": 1.005}]))["groups"][0]["value"] == "1.00"
    assert run(params([{"item": "A", "qty": 10**12}]))["groups"][0]["value"] == "1000000000000.00"


@pytest.mark.parametrize(
    "data",
    [
        params([{"qty": 1}]),
        params([{"item": "A", "qty": True}]),
        params([{"item": "A", "qty": "1"}]),
        params([{"item": "A", "qty": float("inf")}]),
        params([{"item": "A", "qty": 1}], group_by=["item", "item"]),
        params([{"item": "A", "qty": 1}] * 301),
    ],
)
def test_bad_input(data):
    with pytest.raises(ValueError):
        run(data)
