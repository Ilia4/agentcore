from agentcore.evaluation.metrics import clustered_interval, known_numbers, pair_delta, side_summary


def test_unknown_values_and_failed_runs_remain_in_denominators():
    a = {
        "status": "correct",
        "input_tokens": 60,
        "output_tokens": 30,
        "total_tokens": 90,
        "observed_calls": 1,
        "wall_ms": 20,
    }
    b = {
        "status": "model_error",
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "observed_calls": 1,
        "wall_ms": 30,
    }
    report = side_summary([a, b])
    assert report["correctness"] == 0.5 and report["correctness_evaluated"] == 1
    assert report["total_tokens"]["missing"] == 1 and report["total_tokens"]["total"] == 90
    assert pair_delta(a, b)["wall_ms"] == -10 and pair_delta(a, b)["correctness"] == -1
    assert pair_delta(a, b)["total_tokens"] is None
    assert known_numbers([None])["total"] is None and known_numbers([0])["total"] == 0


def test_bootstrap_counts_independent_tasks_and_preserves_negative_deltas():
    assert clustered_interval({"only": [5] * 100}, 71) is None
    samples = {str(index): [-5, -7, -6] for index in range(20)}
    assert clustered_interval(samples, 71) == [-6, -6]
