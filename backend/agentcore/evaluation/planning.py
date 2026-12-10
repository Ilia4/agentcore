from dataclasses import dataclass
from decimal import Decimal
from random import Random
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, JsonValue, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.evaluation.adapters import EvaluationProfile, EvaluationTurn, Mode
from agentcore.evaluation.contracts import Tool
from agentcore.evaluation.models import BenchmarkSuite, BenchmarkTask
from agentcore.evaluation.registry import task_contract
from agentcore.registry.manifest import StrictModel, check_version
from agentcore.registry.models import Skill, SkillActive, SkillPackage, SkillVersion
from agentcore.testing.specification import Digest, Identifier, content_digest

CacheState = Literal["cold", "warm", "unknown"]


class ToolPin(StrictModel):
    tool: Tool
    version: str = Field(max_length=64)
    digest: Digest

    @model_validator(mode="after")
    def semantic_version(self) -> "ToolPin":
        check_version(self.version)
        return self


class ExperimentLimits(StrictModel):
    repetitions: int = Field(default=1, ge=1, le=5)
    task_limit: int = Field(default=1, ge=1, le=60)
    parallelism: int = Field(default=1, ge=1, le=8)
    token_budget: int = Field(ge=1, le=10_000_000)
    call_budget: int = Field(ge=1, le=10_000)
    duration_seconds: int = Field(default=600, ge=1, le=7200)
    money_budget: Decimal | None = Field(
        default=None, gt=0, max_digits=12, decimal_places=4, strict=False
    )
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    max_correctness_drop: float = Field(default=0, ge=0, le=1)

    @model_validator(mode="after")
    def currency_pair(self) -> "ExperimentLimits":
        if (self.money_budget is None) != (self.currency is None):
            raise ValueError("A money budget needs currency and amount.")
        return self


class ExperimentConfiguration(StrictModel):
    profile: EvaluationProfile
    suite_digest: Digest
    tools: tuple[ToolPin, ...] = Field(default=(), max_length=3)
    system_prompt_revision: Identifier = "evaluation-v1"
    environment_fingerprint: Digest
    generation_settings: dict[str, JsonValue] = Field(default_factory=dict, max_length=12)
    cache: CacheState = "unknown"
    seed: int = Field(ge=0, le=2**32 - 1)
    limits: ExperimentLimits

    @model_validator(mode="after")
    def unique_tools(self) -> "ExperimentConfiguration":
        if len({pin.tool for pin in self.tools}) != len(self.tools):
            raise ValueError("One version per tool is allowed.")
        return self

    @property
    def fingerprint(self) -> str:
        snapshot = self.model_dump(mode="json")
        snapshot["tools"] = [
            pin.model_dump(mode="json") for pin in sorted(self.tools, key=lambda pin: pin.tool)
        ]
        return content_digest(snapshot)


@dataclass(frozen=True)
class PlannedPair:
    identity: UUID
    task: BenchmarkTask
    repetition: int
    position: int
    order: tuple[Mode, Mode]


def build_pairs(
    identity: UUID, records: list[BenchmarkTask], configuration: ExperimentConfiguration
) -> list[PlannedPair]:
    if configuration.limits.task_limit > len(records):
        raise ApiError(422, "insufficient_tasks", "The suite has fewer tasks than requested.")
    rng = Random(configuration.seed)
    candidates = sorted(records, key=lambda task: task.task_key)
    selected = rng.sample(candidates, configuration.limits.task_limit)
    first_mode_b = bool(rng.getrandbits(1))
    pairs: list[PlannedPair] = []
    for repetition in range(1, configuration.limits.repetitions + 1):
        for task in selected:
            position = len(pairs)
            order: tuple[Mode, Mode] = (
                ("B", "A") if first_mode_b != bool(position % 2) else ("A", "B")
            )
            pairs.append(
                PlannedPair(
                    uuid5(identity, f"{task.id}:{repetition}"), task, repetition, position, order
                )
            )
    return pairs


def turn_for(experiment: UUID, pair: PlannedPair, mode: Mode) -> EvaluationTurn:
    body = task_contract(pair.task)
    identity = uuid5(pair.identity, mode)
    return EvaluationTurn(
        experiment_id=experiment,
        pair_id=pair.identity,
        task_id=pair.task.id,
        run_id=identity,
        repetition=pair.repetition,
        mode=mode,
        session_id=uuid5(identity, "session"),
        input_digest=pair.task.input_digest,
        prompt=body.prompt,
        input=body.input,
        output_schema=body.output_schema,
        timeout_seconds=body.timeout_seconds,
        max_tokens=body.max_tokens,
        max_model_calls=body.max_model_calls,
    )


def check_pins(db: Session, suite: BenchmarkSuite, pins: tuple[ToolPin, ...]) -> None:
    if not pins:
        return
    available = {record.tool: record for record in available_pins(db, suite)}
    for pin in pins:
        if available.get(pin.tool) != pin:
            raise ApiError(
                409, "evaluation_tool_changed", "A pinned tool is unavailable in this project."
            )


def available_pins(db: Session, suite: BenchmarkSuite) -> list[ToolPin]:
    rows = db.execute(
        select(Skill.tool_id, SkillVersion.version, SkillPackage.digest)
        .join(Skill, SkillVersion.skill_id == Skill.id)
        .join(SkillActive, SkillActive.version_id == SkillVersion.id)
        .join(SkillPackage, SkillVersion.package_id == SkillPackage.id)
        .where(
            Skill.owner_id == suite.owner_id,
            Skill.project_slug == suite.project_slug,
            Skill.tool_id.in_(("aggregate_table", "compare_columns", "merge_tables")),
            Skill.enabled.is_(True),
            SkillVersion.origin == "trusted_fixture",
            SkillVersion.status == "published",
        )
    )
    return [
        ToolPin.model_validate({"tool": tool, "version": version, "digest": digest})
        for tool, version, digest in rows
    ]
