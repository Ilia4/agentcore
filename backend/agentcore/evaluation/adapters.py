from collections.abc import Callable, Mapping
from time import monotonic
from typing import Literal, Protocol
from uuid import UUID

from pydantic import Field, ValidationError, model_validator

from agentcore.ai.contracts import Count, Usage
from agentcore.registry.manifest import StrictModel, bounded_json
from agentcore.testing.specification import Digest, Object

Provenance = Literal["fake", "hermes_loopback", "model_synthetic_input", "model_approved_input"]
Mode = Literal["A", "B"]
Stop = Callable[[], bool]
Outcome = Literal["completed", "cancelled", "timeout", "model_error", "invalid_output"]


class EvaluationProfile(StrictModel):
    runtime: str
    runtime_version: str
    provider: str | None
    model: str | None
    model_version: str | None = None
    provenance: Provenance
    fresh_sessions: bool
    isolated_profile: bool
    cancellation: bool
    usage: bool
    hard_budget_control: bool
    base_tools: tuple[str, ...] = ()
    connector_version: str | None = None
    bridge_version: str | None = None
    max_parallel: int = Field(default=1, ge=1, le=8)


class EvaluationTurn(StrictModel):
    experiment_id: UUID
    task_id: UUID
    run_id: UUID
    pair_id: UUID
    repetition: int = Field(ge=1)
    mode: Mode
    session_id: UUID
    input_digest: Digest
    prompt: str = Field(max_length=2400)
    input: Object
    output_schema: Object | None = None
    timeout_seconds: int = Field(ge=1, le=180)
    max_tokens: int = Field(ge=1, le=100_000)
    max_model_calls: int = Field(ge=1, le=20)

    def message(self) -> Object:
        return {"prompt": self.prompt, "input": self.input, "output_schema": self.output_schema}


class TurnResult(StrictModel):
    outcome: Outcome
    output: Object | None = None
    usage: Usage | None = None
    wall_ms: Count | None = None

    @model_validator(mode="after")
    def validate_output(self) -> "TurnResult":
        if (self.outcome == "completed") != (self.output is not None):
            raise ValueError("Only a completed turn can carry structured output.")
        if self.output is not None:
            bounded_json(self.output, max_bytes=24_576, nodes=4000, depth=16)
        return self


class EvaluationAdapter(Protocol):
    def inspect(self) -> EvaluationProfile: ...

    def run(self, turn: EvaluationTurn, cancelled: Stop) -> TurnResult: ...


class FakeEvaluationAdapter:
    def __init__(self, replies: Mapping[tuple[UUID, Mode], TurnResult]):
        self.replies = dict(replies)

    def inspect(self) -> EvaluationProfile:
        return EvaluationProfile(
            runtime="fixture",
            runtime_version="1",
            provider="synthetic",
            model="test-fixture",
            model_version="1",
            provenance="fake",
            fresh_sessions=True,
            isolated_profile=True,
            cancellation=True,
            usage=True,
            hard_budget_control=True,
            connector_version="0.1.0",
        )

    def run(self, turn: EvaluationTurn, cancelled: Stop) -> TurnResult:
        if cancelled():
            return TurnResult(outcome="cancelled")
        reply = self.replies.get((turn.task_id, turn.mode), TurnResult(outcome="model_error"))
        if reply.usage is not None:
            usage = reply.usage.model_copy(
                update={
                    "source": "synthetic",
                    "session_id": str(turn.session_id),
                    "model": "test-fixture",
                    "provider": "synthetic",
                }
            )
            return reply.model_copy(update={"usage": usage})
        return reply


class PinnedHermesTurn(Protocol):
    def verify(self) -> None: ...

    def execute(self, payload: Object, seconds: float, cancelled: Stop) -> Object: ...


class HermesEvaluationAdapter:
    """Use the verified Agent Bridge runtime with a disposable loopback profile."""

    def __init__(self, runtime: PinnedHermesTurn):
        self.runtime = runtime

    def inspect(self) -> EvaluationProfile:
        self.runtime.verify()
        return EvaluationProfile(
            runtime="hermes",
            runtime_version="0.21.5",
            provider="custom",
            model="synthetic-bridge",
            provenance="hermes_loopback",
            fresh_sessions=True,
            isolated_profile=True,
            cancellation=True,
            usage=True,
            hard_budget_control=False,
            bridge_version="0.1.0",
        )

    def run(self, turn: EvaluationTurn, cancelled: Stop) -> TurnResult:
        if cancelled():
            return TurnResult(outcome="cancelled")
        if turn.mode == "B":
            return TurnResult(outcome="model_error")
        start = monotonic()
        wire = self.runtime.execute(
            {
                **turn.message(),
                "max_output_tokens": turn.max_tokens,
                "system_prompt": "Solve the task and return a single JSON object.",
            },
            turn.timeout_seconds,
            cancelled,
        )
        elapsed = round((monotonic() - start) * 1000)
        if wire.get("status") != "completed":
            errors: dict[str, Outcome] = {
                "cancelled": "cancelled",
                "deadline_exceeded": "timeout",
                "invalid_result": "invalid_output",
            }
            error = wire.get("error")
            return TurnResult(
                outcome=errors.get(error, "model_error")
                if isinstance(error, str)
                else "model_error",
                wall_ms=elapsed,
            )
        try:
            output = wire.get("result")
            if not isinstance(output, dict):
                return TurnResult(outcome="invalid_output", wall_ms=elapsed)
            observed = (
                Usage.model_validate(wire.get("usage")) if wire.get("usage") is not None else None
            )
            return TurnResult(
                outcome="completed", output=output, usage=observed, wall_ms=elapsed
            )
        except ValidationError:
            return TurnResult(outcome="invalid_output", wall_ms=elapsed)
