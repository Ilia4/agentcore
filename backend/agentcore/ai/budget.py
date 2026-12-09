import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agentcore.ai.contracts import BridgeDeclaration, Identifier, Usage, WireModel
from agentcore.ai.models import AgentBridge, AIJob, BudgetPolicy, BudgetReservation, ModelPrice
from agentcore.api.errors import ApiError
from agentcore.patterns.grouping import lock_scope

Positive = Annotated[int, Field(gt=0, le=100_000_000, strict=True)]
Amount = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=8)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class BudgetLimits(WireModel):
    max_jobs: Positive = 6
    max_calls: Positive = 6
    max_tokens: Positive = 50_000
    max_revisions: Annotated[int, Field(ge=0, le=4)] = 2
    max_seconds: Annotated[int, Field(ge=15, le=1800)] = 900
    max_context_bytes: Annotated[int, Field(ge=1024, le=160 * 1024)] = 64 * 1024
    max_package_bytes: Annotated[int, Field(ge=1024, le=192 * 1024)] = 128 * 1024
    daily_tokens: Positive = 250_000
    monthly_tokens: Positive = 2_500_000
    agent_daily_tokens: Positive = 150_000
    role_daily_tokens: Positive = 150_000
    parallel_builds: Annotated[int, Field(ge=1, le=8)] = 1
    max_money: Amount | None = None
    currency: Currency | None = None

    @model_validator(mode="after")
    def money_currency(self):
        if (self.max_money is None) != (self.currency is None):
            raise ValueError("A monetary cap requires a currency.")
        return self


class PriceInput(WireModel):
    provider: Identifier
    model: Identifier
    version: Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,40}$")]
    currency: Currency
    input_rate: Amount
    output_rate: Amount
    cached_rate: Amount | None = None
    effective_at: AwareDatetime


def limits_for(db: Session, owner: UUID, project: str) -> BudgetLimits:
    policy = db.get(BudgetPolicy, (owner, project))
    return BudgetLimits.model_validate(policy.limits) if policy is not None else BudgetLimits()


def stop(code: str) -> None:
    raise ApiError(409, code, "The budget controller blocked the next AI job.")


def balance(item: BudgetReservation, unit: Literal["tokens", "calls"]) -> int:
    if item.status == "released":
        return 0
    reserved = item.tokens if unit == "tokens" else item.calls
    observed = item.observed_tokens if unit == "tokens" else item.observed_calls
    return (
        observed
        if observed is not None and item.status == "settled"
        else max(reserved, observed or 0)
    )


def quote(
    db: Session, job: AIJob, limits: BudgetLimits, tokens: int, now: datetime
) -> tuple[ModelPrice | None, Decimal | None]:
    bridge = db.get_one(AgentBridge, job.bridge_id)
    declaration = BridgeDeclaration.model_validate(bridge.declaration)
    price = (
        db.scalar(
            select(ModelPrice)
            .where(
                ModelPrice.owner_id == job.owner_id,
                ModelPrice.model == declaration.model,
                ModelPrice.provider == declaration.provider,
                ModelPrice.effective_at <= now,
                ModelPrice.currency == limits.currency,
            )
            .order_by(ModelPrice.effective_at.desc(), ModelPrice.version.desc())
            .limit(1)
        )
        if limits.currency is not None
        else None
    )
    if price is None:
        if limits.max_money is not None:
            stop("unknown_price")
        return None, None
    ceiling = max(price.input_rate, price.output_rate, price.cached_rate or Decimal(0))
    return price, ceiling * Decimal(tokens) / Decimal(1_000_000)


def reserve(db: Session, job: AIJob, *, tokens: int, calls: int) -> BudgetReservation:
    lock_scope(db, job.owner_id, job.project_slug)
    if db.get(BudgetReservation, job.id) is not None or job.status != "queued":
        raise ApiError(
            409, "budget_reservation_conflict", "This job already has a budget reservation."
        )
    limits = limits_for(db, job.owner_id, job.project_slug)
    now = datetime.now(UTC)
    if job.deadline <= now or job.deadline > now + timedelta(seconds=limits.max_seconds):
        stop("deadline_exceeded")
    if len(json.dumps(job.payload, ensure_ascii=False).encode()) > limits.max_context_bytes:
        stop("context_limit_exceeded")
    if tokens <= 0 or calls <= 0:
        stop("budget_control_unavailable")
    start_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start_month = start_day.replace(day=1)
    rows = db.execute(
        select(BudgetReservation, AIJob)
        .join(AIJob)
        .where(
            AIJob.owner_id == job.owner_id,
            AIJob.project_slug == job.project_slug,
            or_(
                AIJob.pipeline_id == job.pipeline_id,
                BudgetReservation.created_at >= start_month,
                BudgetReservation.status.in_(("reserved", "held")),
            ),
        )
    ).all()
    pipeline = [
        reservation for reservation, related in rows if related.pipeline_id == job.pipeline_id
    ]
    active = {
        related.pipeline_id
        for _, related in rows
        if related.status in {"running", "queued"} and related.pipeline_id != job.pipeline_id
    }
    if len(active) >= limits.parallel_builds:
        stop("agent_unavailable")
    if len(pipeline) >= limits.max_jobs:
        stop("job_limit_exceeded")
    if sum(balance(item, "calls") for item in pipeline) + calls > limits.max_calls:
        stop("call_limit_exceeded")
    if sum(balance(item, "tokens") for item in pipeline) + tokens > limits.max_tokens:
        stop("token_budget_exceeded")
    daily = [
        (reservation, related)
        for reservation, related in rows
        if reservation.created_at >= start_day or reservation.status in ("reserved", "held")
    ]
    monthly = [
        reservation
        for reservation, _ in rows
        if reservation.created_at >= start_month or reservation.status in ("reserved", "held")
    ]
    applicable = (
        (limits.daily_tokens, [item for item, _ in daily]),
        (limits.monthly_tokens, monthly),
        (
            limits.agent_daily_tokens,
            [item for item, related in daily if related.bridge_id == job.bridge_id],
        ),
        (limits.role_daily_tokens, [item for item, related in daily if related.role == job.role]),
    )
    if any(
        sum(balance(item, "tokens") for item in entries) + tokens > cap
        for cap, entries in applicable
    ):
        stop("token_budget_exceeded")
    price, amount = quote(db, job, limits, tokens, now)
    if limits.max_money is not None:
        billed = [item.estimated_ceiling for item in pipeline if item.status != "released"]
        if amount is None or any(value is None for value in billed):
            stop("unknown_price")
        elif (
            sum((value for value in billed if value is not None), Decimal(0)) + amount
            > limits.max_money
        ):
            stop("monetary_budget_exceeded")
    reserved = BudgetReservation(
        job_id=job.id,
        tokens=tokens,
        calls=calls,
        price_id=price.id if price else None,
        estimated_ceiling=amount,
    )
    db.add(reserved)
    db.flush()
    return reserved


def settle(db: Session, job: AIJob) -> None:
    if job.status in {"queued", "running"}:
        return
    reserved = db.get(BudgetReservation, job.id, with_for_update=True)
    if reserved is None or reserved.status != "reserved":
        return
    if job.lease_hash is None:
        reserved.status = "released"
        return
    usage = Usage.model_validate(job.usage) if job.usage is not None else None
    reserved.observed_tokens = usage.total_tokens if usage is not None else None
    reserved.observed_calls = usage.observed_calls if usage is not None else None
    if (
        job.status == "unknown"
        or reserved.observed_tokens is None
        or reserved.observed_calls is None
    ):
        reserved.status = "held"
        if job.status == "completed":
            job.status, job.error = "unknown", "usage_unknown"
            job.result = None
        return
    reserved.status = "settled"
    error = (
        "token_budget_exceeded"
        if reserved.observed_tokens > reserved.tokens
        else "call_limit_exceeded"
        if reserved.observed_calls > reserved.calls
        else None
    )
    if error is not None:
        job.status, job.error, job.result = "failed", error, None
