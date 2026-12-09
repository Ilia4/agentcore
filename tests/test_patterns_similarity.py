from uuid import uuid4

import pytest

from agentcore.patterns.ast_features import extract
from agentcore.patterns.exact import fingerprint
from agentcore.patterns.similarity import Evidence, compare, description_tags, io_tags, task_count


def evidence(code, description="", data=None):
    original, normalized, _ = fingerprint(code, "python")
    return Evidence(
        original,
        normalized,
        extract(code),
        description_tags(description),
        io_tags(*data) if data else frozenset(),
    )


def test_independent_task_identity_keeps_retry_and_null_out_of_count():
    agent, peer, task = uuid4(), uuid4(), uuid4()
    assert (
        task_count(
            [
                (agent, "p", task),
                (agent, "p", task),
                (agent, "p", None),
                (peer, "p", task),
                (agent, "q", task),
            ]
        )
        == 3
    )


def test_missing_features_contribute_zero_and_exact_is_explained_separately():
    same = compare(evidence("x = 0"), evidence("x=0"))
    assert same.score == 0.35 and same.match == "normalized"
    assert same.as_dict()["available"]["io"] is False
    assert same.accepted(0.8)


def test_unrecognized_library_and_file_type_do_not_add_evidence():
    a = evidence("import synthetic_package_a\nx = 0", data=("other", None))
    b = evidence("import synthetic_package_b\nx = 0", data=("other", None))
    result = compare(a, b)
    assert result.components["libraries"] is None
    assert result.components["io"] is None


@pytest.mark.parametrize(
    ("a", "b", "rule"),
    [
        ("return abs(x) + 2", "return abs(x) - 2", "arithmetic"),
        ("return sum(x) * 2", "return sum(x) * 3", "numeric_rules"),
        ("return ('USD',sum(x))", "return ('EUR',sum(x))", "currency"),
        ("return x.merge(x, how='left')", "return x.merge(x, how='inner')", "join_kind"),
        ("return x.fillna(0)", "return x.dropna()", "null_policy"),
        ("return round(sum(x), 2)", "return round(sum(x), 3)", "rounding"),
        (
            "return x.drop_duplicates(keep='first')",
            "return x.drop_duplicates(keep='last')",
            "duplicates",
        ),
    ],
)
def test_tuning_negatives_are_rejected_even_at_low_threshold(a, b, rule):
    result = compare(
        evidence(f"def calculate(x):\n    {a}"), evidence(f"def calculate(x):\n    {b}")
    )
    assert rule in result.conflicts
    assert not result.accepted(0.01)


def test_tuning_positive_bilingual_renamed_implementation():
    a = evidence(
        "import csv\ndef calc(rows):\n    return sum(rows)\n", "sum quantity", ("csv", "json")
    )
    b = evidence(
        "import csv\ndef calc(values):\n    return sum(values)\n",
        "сумма количества",
        ("csv", "json"),
    )
    result = compare(a, b)
    assert result.score == 1 and not result.conflicts and result.accepted(0.80)
