from agentcore.patterns.ast_features import extract
from agentcore.patterns.static import inspect_source


def test_scoped_renaming_and_operator_semantics():
    base = extract("def calculate(rows):\n    subtotal = len(rows)\n    return subtotal + 2\n")
    renamed = extract("def calculate(values):\n    count = len(values)\n    return count + 2\n")
    changed = extract("def calculate(values):\n    count = len(values)\n    return count - 2\n")
    assert base["structural"] == renamed["structural"] != changed["structural"]
    assert base["semantic"]["operators"] == ["Add"]
    assert changed["semantic"]["operators"] == ["Sub"]
    assert base["operations"] == ["count"]


def test_static_child_does_not_run_input_or_save_literals():
    result = inspect_source('raise RuntimeError("synthetic-confidential-fixture")\n')
    assert result["status"] == "analyzed"
    assert "synthetic-confidential-fixture" not in repr(result)
    assert inspect_source("def invalid(")["status"] == "invalid_syntax"
    assert inspect_source("x=1\n" * 800)["status"] == "too_complex"
    assert inspect_source("x=1", timeout=0.001)["status"] == "timed_out"


def test_minimized_table_features():
    result = extract(
        'import pandas\ndef work(df):\n    return df.merge(df, how="left").fillna(0)["amount"]\n'
    )
    assert result["libraries"] == ["pandas"]
    assert result["semantic"]["join_kind"] == ["left"]
    assert result["semantic"]["null_policy"] == ["null_fill"]
    assert "column_names" in result["parameters"]
    assert "amount" not in repr(result)
