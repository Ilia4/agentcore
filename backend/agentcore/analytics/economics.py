from decimal import ROUND_CEILING, Decimal, localcontext
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session

from agentcore.ai.contracts import Identifier, WireModel
from agentcore.analytics.aggregation import UsageFilter, grouped, period_rows, summary_for
from agentcore.analytics.build_costs import owned_skill
from agentcore.analytics.models import EconomicMeasurement
from agentcore.analytics.pricing import Amount, Currency
from agentcore.api.errors import ApiError
from agentcore.approvals.models import ApprovalDecision
from agentcore.db.models import Agent
from agentcore.patterns.grouping import lock_scope
from agentcore.pipeline.models import PipelineRun
from agentcore.registry.lifecycle import checked_package
from agentcore.registry.models import Skill, SkillVersion
from agentcore.testing.specification import content_digest

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Tokens = Annotated[int, Field(ge=0, le=1_000_000_000_000)]


class EvaluationObservation(WireModel):
    run_id: UUID
    agent_id: UUID
    provider: Identifier
    model: Identifier
    model_version: Identifier | None = None
    configuration_digest: Digest
    input_digest: Digest
    expected_revision: Identifier
    cache: Literal["cold", "warm", "unknown"]
    correctness: Literal["correct", "incorrect", "unverified", "partial"]
    coverage: Literal["complete", "partial", "unknown"]
    input_tokens: Tokens | None = None
    output_tokens: Tokens | None = None
    total_tokens: Tokens | None = None
    wall_ms: int | None = Field(default=None, ge=0)
    cost: Amount | None = None
    currency: Currency | None = None
    cost_status: Literal["billed", "estimated", "unknown"] = "unknown"
    fallback: bool | None = None

    @model_validator(mode="after")
    def measured_cost(self) -> "EvaluationObservation":
        if self.cost_status == "unknown" and (self.cost is not None or self.currency is not None):
            raise ValueError("An unknown cost cannot specify a monetary value.")
        if self.cost_status != "unknown" and (self.cost is None or self.currency is None):
            raise ValueError("A known cost requires both amount and currency.")
        if (
            self.total_tokens is not None
            and self.input_tokens is not None
            and self.output_tokens is not None
        ):
            if self.total_tokens < self.input_tokens + self.output_tokens:
                raise ValueError("Total tokens cannot be below the two primary categories.")
        return self


class EvaluationPair(WireModel):
    schema_version: Literal[1] = 1
    experiment_id: UUID
    benchmark_task_id: UUID
    pair_id: UUID
    skill_version_id: UUID
    package_digest: Digest
    connector_version: Identifier
    repetition: int = Field(ge=1, le=1000)
    occurred_at: AwareDatetime
    source: Literal["evaluation_lab", "synthetic_fixture"]
    baseline: EvaluationObservation
    agentcore: EvaluationObservation

    @model_validator(mode="after")
    def independent_runs(self) -> "EvaluationPair":
        if self.baseline.run_id == self.agentcore.run_id:
            raise ValueError("A measurement requires distinct runs.")
        if self.source == "synthetic_fixture" and any(
            side.cost_status == "billed" for side in (self.baseline, self.agentcore)
        ):
            raise ValueError("Synthetic measurements cannot contain billed expenses.")
        return self


class SimulationInput(WireModel):
    unit: Literal["tokens", "money"] = "tokens"
    currency: Currency | None = None
    build: Amount
    baseline_per_use: Amount | None = None
    agentcore_per_use: Amount | None = None
    uses: int = Field(ge=0, le=1_000_000)
    fixed_maintenance: Amount = Decimal(0)
    variable_maintenance: Amount = Decimal(0)

    @model_validator(mode="after")
    def monetary_unit(self) -> "SimulationInput":
        if (self.unit == "money") != (self.currency is not None):
            raise ValueError("Money simulations require one currency.")
        return self


class SimulationResult(WireModel):
    mode: Literal["simulation"] = "simulation"
    state: Literal["insufficient_data", "not_profitable", "projected"]
    baseline_total: Decimal | None = None
    runtime_total: Decimal | None = None
    full_total: Decimal | None = None
    gross: Decimal | None = None
    net: Decimal | None = None
    percent_reduction: Decimal | None = None
    break_even: int | None = None


class EvaluationExpenses(WireModel):
    """Complete expenses for the exact report scope, supplied by a trusted measurement source."""

    build_tokens: Tokens | None = None
    maintenance_tokens: Tokens | None = None
    fixed_maintenance_tokens: Tokens | None = None
    variable_maintenance_per_use: Amount | None = None
    money_by_currency: dict[Currency, tuple[Amount, Amount]] = Field(default_factory=dict)
    evidence_digest: Digest


def measured_economy(gross: int | None, pairs: int, expenses: EvaluationExpenses | None) -> dict:
    result: dict = {
        "net_tokens": None,
        "maintenance_tokens": None,
        "break_even": None,
        "recovery_state": "insufficient_data",
        "average_tokens_saved": None,
    }
    if gross is None or not pairs:
        return result
    average = Decimal(gross) / pairs
    result["average_tokens_saved"] = str(average)
    if expenses is not None:
        result["maintenance_tokens"] = expenses.maintenance_tokens
        if expenses.build_tokens is not None and expenses.maintenance_tokens is not None:
            net = gross - expenses.build_tokens - expenses.maintenance_tokens
            result["net_tokens"] = net
            result["recovery_state"] = (
                "recovered"
                if net >= 0 and gross > 0
                else "not_yet_recovered"
                if average > 0
                else "not_profitable"
            )
        if (
            expenses.build_tokens is not None
            and expenses.fixed_maintenance_tokens is not None
            and expenses.variable_maintenance_per_use is not None
        ):
            result["break_even"] = break_even(
                Decimal(expenses.build_tokens + expenses.fixed_maintenance_tokens),
                average - expenses.variable_maintenance_per_use,
            )
    return result


def break_even(fixed: Decimal, saving: Decimal) -> int | None:
    return int((fixed / saving).to_integral_value(rounding=ROUND_CEILING)) if saving > 0 else None


def simulate(body: SimulationInput) -> SimulationResult:
    if body.baseline_per_use is None or body.agentcore_per_use is None:
        return SimulationResult(state="insufficient_data")
    with localcontext() as context:
        context.prec = 38
        baseline = body.baseline_per_use * body.uses
        runtime = body.agentcore_per_use * body.uses
        fixed = body.build + body.fixed_maintenance
        full = runtime + fixed + body.variable_maintenance * body.uses
        net = baseline - full
        per_use = body.baseline_per_use - body.agentcore_per_use - body.variable_maintenance
        return SimulationResult(
            state="projected" if per_use > 0 else "not_profitable",
            baseline_total=baseline,
            runtime_total=runtime,
            full_total=full,
            gross=baseline - runtime,
            net=net,
            percent_reduction=net / baseline * 100 if baseline else None,
            break_even=break_even(fixed, per_use),
        )


def comparable(pair: EvaluationPair) -> bool:
    left, right = pair.baseline, pair.agentcore
    fields = (
        "agent_id",
        "provider",
        "model",
        "model_version",
        "configuration_digest",
        "input_digest",
        "expected_revision",
        "cache",
    )
    return (
        left.correctness == right.correctness == "correct"
        and left.model_version is not None
        and left.cache != "unknown"
        and all(getattr(left, field) == getattr(right, field) for field in fields)
    )


def register_evaluation_pair(
    db: Session, owner: UUID, project: str, pair: EvaluationPair
) -> EconomicMeasurement:
    """Internal M12 integration. No route accepts these records from employee agents."""
    lock_scope(db, owner, project)
    row = db.execute(
        select(Skill, SkillVersion)
        .join(SkillVersion)
        .where(
            Skill.owner_id == owner,
            Skill.project_slug == project,
            SkillVersion.id == pair.skill_version_id,
        )
    ).one_or_none()
    agents = set(
        db.scalars(
            select(Agent.id).where(
                Agent.owner_id == owner,
                Agent.project_slug == project,
                Agent.id.in_((pair.baseline.agent_id, pair.agentcore.agent_id)),
            )
        )
    )
    synthetic = pair.source == "synthetic_fixture"
    if (
        row is None
        or agents != {pair.baseline.agent_id, pair.agentcore.agent_id}
        or (not synthetic and project.startswith("synthetic-"))
    ):
        raise ApiError(
            404,
            "evaluation_scope_mismatch",
            "Tool or agent was not found in the measurement scope.",
        )
    if checked_package(db, row[1]).digest != pair.package_digest:
        raise ApiError(409, "evaluation_package_mismatch", "Exact package digest is required.")
    observation = pair.model_dump(mode="json")
    digest = content_digest(observation)
    previous = db.scalar(
        select(EconomicMeasurement).where(
            EconomicMeasurement.owner_id == owner,
            EconomicMeasurement.project_slug == project,
            EconomicMeasurement.pair_id == pair.pair_id,
        )
    )
    if previous:
        if previous.digest != digest:
            raise ApiError(
                409, "evaluation_pair_conflict", "Pair identity already has different data."
            )
        return previous
    ids = (pair.baseline.run_id, pair.agentcore.run_id)
    if db.scalar(
        select(EconomicMeasurement.id)
        .where(
            EconomicMeasurement.owner_id == owner,
            EconomicMeasurement.project_slug == project,
            or_(
                EconomicMeasurement.baseline_run_id.in_(ids),
                EconomicMeasurement.agentcore_run_id.in_(ids),
            ),
        )
        .limit(1)
    ):
        raise ApiError(409, "evaluation_run_reused", "Run is already included in a comparison.")
    result = EconomicMeasurement(
        owner_id=owner,
        project_slug=project,
        pair_id=pair.pair_id,
        skill_version_id=pair.skill_version_id,
        baseline_run_id=pair.baseline.run_id,
        agentcore_run_id=pair.agentcore.run_id,
        observed_at=pair.occurred_at,
        synthetic=synthetic,
        observation=observation,
        digest=digest,
    )
    db.add(result)
    db.flush()
    return result


def economics(
    db: Session,
    owner: UUID,
    scope: UsageFilter,
    skill_id: UUID | None = None,
    expenses: EvaluationExpenses | None = None,
    *,
    include_breakdown: bool = True,
) -> dict:
    query = (
        select(EconomicMeasurement)
        .join(SkillVersion)
        .where(
            EconomicMeasurement.owner_id == owner,
            EconomicMeasurement.observed_at >= scope.date_from,
            EconomicMeasurement.observed_at < scope.date_to,
            EconomicMeasurement.synthetic == scope.synthetic,
        )
    )
    skill_id = skill_id or scope.skill_id
    if skill_id is not None:
        owned_skill(db, owner, skill_id, scope)
        query = query.where(SkillVersion.skill_id == skill_id)
    if scope.project is not None:
        query = query.where(EconomicMeasurement.project_slug == scope.project)
    if scope.skill_version:
        query = query.where(SkillVersion.version == scope.skill_version)
    query = query.order_by(EconomicMeasurement.observed_at, EconomicMeasurement.id).limit(2001)
    incompatible_filters = (
        scope.bridge_id,
        scope.purpose,
        scope.role,
        scope.usage_source,
        scope.status,
        scope.pipeline_id,
        scope.task_id,
    )
    records = [] if any(incompatible_filters) else list(db.scalars(query))
    truncated = len(records) > 2000
    known, valid = [], []
    money: dict[str, Decimal] = {}
    for row in records[:2000]:
        if content_digest(row.observation) != row.digest:
            continue
        pair = EvaluationPair.model_validate(row.observation)
        left, right = pair.baseline, pair.agentcore
        if (
            (scope.agent_id and left.agent_id != scope.agent_id)
            or (scope.model and left.model != scope.model)
            or (scope.provider and left.provider != scope.provider)
            or (
                scope.currency
                and (left.currency != scope.currency or right.currency != scope.currency)
            )
        ):
            continue
        if not comparable(pair):
            continue
        valid.append(pair)
        if (
            left.coverage == right.coverage == "complete"
            and left.total_tokens is not None
            and right.total_tokens is not None
        ):
            known.append(left.total_tokens - right.total_tokens)
        if (
            not row.synthetic
            and left.coverage == right.coverage == "complete"
            and left.cost_status == right.cost_status == "billed"
            and left.cost is not None
            and right.cost is not None
            and left.currency
            and left.currency == right.currency
            and (scope.currency is None or scope.currency == left.currency)
        ):
            money[left.currency] = money.get(left.currency, Decimal(0)) + left.cost - right.cost
    gross = sum(known) if known and len(known) == len(valid) and not truncated else None
    result = {
        "mode": "observed",
        "state": "insufficient_data" if records else "not_evaluated",
        "synthetic": scope.synthetic,
        "comparable_pairs": len(valid),
        "pairs_with_tokens": len(known),
        "truncated": truncated,
        "known_gross_tokens": sum(known) if known else None,
        "gross_tokens": gross,
        "net_money": None,
        "gross_money_by_currency": {code: str(amount) for code, amount in money.items()},
        "last_observed_at": valid[-1].occurred_at if valid else None,
        **measured_economy(gross, len(valid), expenses if not scope.synthetic else None),
    }
    if not truncated and expenses and not scope.synthetic:
        covered = {
            code: str(amount - sum(expenses.money_by_currency[code], Decimal(0)))
            for code, amount in money.items()
            if code in expenses.money_by_currency
            and len(money) == 1
            and len(valid) > 0
            and all(
                side.currency == code
                and side.cost_status == "billed"
                and side.coverage == "complete"
                for pair in valid
                for side in (pair.baseline, pair.agentcore)
            )
        }
        result["net_money"] = covered or None
    if skill_id is None and include_breakdown:
        rows = period_rows(owner, scope)
        result["normal_usage"] = summary_for(
            db, select(rows).where(rows.c.grain != "ai_job").subquery()
        )
        result["development_usage"] = summary_for(
            db, select(rows).where(rows.c.grain == "ai_job").subquery()
        )
        maintenance = (
            select(ApprovalDecision.id)
            .where(
                ApprovalDecision.owner_id == owner,
                ApprovalDecision.proposal_id == PipelineRun.proposal_id,
                ApprovalDecision.project_slug == PipelineRun.project_slug,
                ApprovalDecision.action == "publish",
                ApprovalDecision.created_at < PipelineRun.created_at,
            )
            .exists()
        )
        jobs = (
            select(
                rows,
                case(
                    (maintenance, "maintenance"),
                    (PipelineRun.status == "published", "published_development"),
                    else_="unpublished_development",
                ).label("allocation"),
            )
            .join(
                PipelineRun,
                (PipelineRun.id == rows.c.pipeline_id) & (PipelineRun.owner_id == owner),
            )
            .where(rows.c.grain == "ai_job")
            .subquery()
        )
        result["development_by_allocation"] = grouped(db, jobs, jobs.c.allocation, limit=3)
    return result
