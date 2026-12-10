from uuid import uuid4

import pytest
from tests.evaluation_benchmarks import packs

from agentcore.api.errors import ApiError
from agentcore.evaluation.adapters import FakeEvaluationAdapter
from agentcore.evaluation.models import BenchmarkTask
from agentcore.evaluation.planning import (
    ExperimentConfiguration,
    ExperimentLimits,
    ToolPin,
    build_pairs,
    turn_for,
)
from agentcore.testing.specification import content_digest


def test_pairs_share_the_exact_task_and_use_independent_repeatable_sessions():
    suite = packs()[0]
    identity = uuid4()
    rows = [
        BenchmarkTask(
            id=uuid4(),
            suite_id=identity,
            task_key=task.task_key,
            specification=task.model_dump(mode="json"),
            input_digest=content_digest(task.input),
            digest=content_digest(task.model_dump(mode="json")),
        )
        for task in suite.tasks
    ]
    pins = (
        ToolPin(tool="merge_tables", version="1.0.0", digest="a" * 64),
        ToolPin(tool="aggregate_table", version="1.0.0", digest="b" * 64),
    )
    config = ExperimentConfiguration(
        profile=FakeEvaluationAdapter({}).inspect(),
        suite_digest=content_digest(suite.model_dump(mode="json")),
        environment_fingerprint="b" * 64,
        seed=35,
        tools=pins,
        limits=ExperimentLimits(task_limit=3, repetitions=2, token_budget=100000, call_budget=100),
    )
    planned = build_pairs(identity, rows, config)
    assert planned == build_pairs(identity, list(reversed(rows)), config)
    assert len(planned) == 6 and {pair.repetition for pair in planned} == {1, 2}
    assert all(
        first.order != next_pair.order
        for first, next_pair in zip(planned, planned[1:], strict=False)
    )
    sessions = set()
    for pair in planned:
        a = turn_for(identity, pair, "A")
        b = turn_for(identity, pair, "B")
        assert a.message() == b.message()
        assert a.input_digest == b.input_digest and a.pair_id == b.pair_id
        assert a.max_model_calls == b.max_model_calls and a.max_tokens == b.max_tokens
        assert a.run_id != b.run_id and a.session_id != b.session_id
        sessions.update((a.session_id, b.session_id))
    assert len(sessions) == 12
    assert (
        config.fingerprint == config.model_copy(update={"tools": tuple(reversed(pins))}).fingerprint
    )
    assert config.fingerprint != config.model_copy(update={"cache": "warm"}).fingerprint
    with pytest.raises(ApiError, match="insufficient_tasks"):
        build_pairs(identity, rows[:2], config)
