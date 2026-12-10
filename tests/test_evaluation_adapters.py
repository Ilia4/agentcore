from uuid import uuid4

from agentcore.ai.contracts import Usage
from agentcore.evaluation.adapters import (
    EvaluationTurn,
    FakeEvaluationAdapter,
    HermesEvaluationAdapter,
    TurnResult,
)
from agentcore.testing.specification import content_digest


def evaluation_turn():
    data = {"values": [2, 4]}
    return EvaluationTurn(
        experiment_id=uuid4(),
        task_id=uuid4(),
        run_id=uuid4(),
        pair_id=uuid4(),
        repetition=1,
        mode="A",
        session_id=uuid4(),
        input_digest=content_digest(data),
        prompt="Найдите сумму.",
        input=data,
        timeout_seconds=5,
        max_tokens=50,
        max_model_calls=1,
    )


def test_fake_adapter_does_not_invent_usage_or_expose_other_tasks():
    turn = evaluation_turn()
    reply = TurnResult(outcome="completed", output={"sum": 6}, usage=Usage(total_tokens=5))
    adapter = FakeEvaluationAdapter({(turn.task_id, "A"): reply})
    result = adapter.run(turn, lambda: False)
    assert adapter.inspect().provenance == "fake"
    assert result.usage.session_id == str(turn.session_id)
    assert result.usage.source == "synthetic" and result.usage.input_tokens is None
    assert adapter.run(turn, lambda: True).outcome == "cancelled"
    assert (
        adapter.run(turn.model_copy(update={"task_id": uuid4()}), lambda: False).outcome
        == "model_error"
    )
    assert set(turn.message()) == {"prompt", "input", "output_schema"}


def test_native_adapter_reports_loopback_capabilities_and_abstains_from_unverified_b():
    class SyntheticTransport:
        wire = {"status": "completed", "result": {"sum": 6}, "usage": {"source": "synthetic"}}

        def verify(self):
            return None

        def execute(self, payload, seconds, cancelled):
            assert "assertion" not in payload and seconds == 5
            return self.wire

    turn = evaluation_turn()
    transport = SyntheticTransport()
    adapter = HermesEvaluationAdapter(transport)
    profile = adapter.inspect()
    assert profile.connector_version is None and not profile.hard_budget_control
    assert profile.model_version is None
    assert adapter.run(turn, lambda: False).output == {"sum": 6}
    assert adapter.run(turn.model_copy(update={"mode": "B"}), lambda: False).output is None
    transport.wire = {"status": "unknown", "error": "deadline_exceeded"}
    assert adapter.run(turn, lambda: False).outcome == "timeout"
