from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy import case, distinct, func, literal, null, select, tuple_
from sqlalchemy.orm import Session

from agentcore.ai.models import ModelPrice
from agentcore.analytics.usage import TOKENS, Purpose, usage_records
from agentcore.api.errors import ApiError

Bucket = Literal["hour", "day", "week", "month"]
Dimension = Literal[
    "agent_id",
    "bridge_id",
    "provider",
    "model",
    "role",
    "purpose",
    "project",
    "task_id",
    "pipeline_id",
    "skill_version",
]


class UsageFilter(BaseModel):
    project: str | None = Field(default=None, max_length=64)
    agent_id: UUID | None = None
    bridge_id: UUID | None = None
    provider: str | None = Field(default=None, max_length=128)
    model: str | None = Field(default=None, max_length=128)
    role: Literal["builder", "reviewer", "tester"] | None = None
    purpose: Purpose | None = None
    status: str | None = Field(default=None, max_length=40)
    task_id: UUID | None = None
    pipeline_id: UUID | None = None
    skill_id: UUID | None = None
    skill_version: str | None = Field(default=None, max_length=64)
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    usage_source: str | None = Field(default=None, max_length=96)
    synthetic: bool = False
    date_from: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC) - timedelta(days=30))
    date_to: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    timezone: Annotated[str, Field(pattern=r"^[A-Za-z0-9_+/-]{1,64}$")] = "UTC"

    @model_validator(mode="after")
    def period(self) -> "UsageFilter":
        length = self.date_to - self.date_from
        if not timedelta(0) < length <= timedelta(days=93):
            raise ValueError("Report intervals must be positive and no longer than 93 days.")
        self.date_from = self.date_from.astimezone(UTC)
        self.date_to = self.date_to.astimezone(UTC)
        return self


FILTER_COLUMNS = (
    "agent_id",
    "bridge_id",
    "provider",
    "model",
    "role",
    "purpose",
    "status",
    "task_id",
    "pipeline_id",
    "skill_id",
    "skill_version",
    "usage_source",
)


def filter_rows(source, scope: UsageFilter):
    query = select(source).where(
        source.c.synthetic == scope.synthetic,
        source.c.occurred_at >= scope.date_from,
        source.c.occurred_at < scope.date_to,
        *(
            source.c[name] == getattr(scope, name)
            for name in FILTER_COLUMNS
            if getattr(scope, name) is not None
        ),
    )
    if scope.currency is None:
        return query
    c = source.c
    candidate_tariff = (
        select(ModelPrice.id)
        .where(
            ModelPrice.owner_id == c.owner_id,
            ModelPrice.currency == scope.currency,
            ModelPrice.provider == c.provider,
            ModelPrice.model == c.model,
            ModelPrice.model_version.is_not_distinct_from(c.model_version),
            ModelPrice.effective_at <= c.occurred_at,
        )
        .order_by(ModelPrice.effective_at.desc(), ModelPrice.id.desc())
        .limit(1)
        .correlate(source)
        .scalar_subquery()
    )
    return query.where(
        ~c.synthetic,
        (c.currency == scope.currency)
        | (
            c.currency.is_(None)
            & (c.grain == "model_call")
            & select(ModelPrice.id)
            .where(
                ModelPrice.id == candidate_tariff,
                ModelPrice.valid_to.is_(None) | (ModelPrice.valid_to > c.occurred_at),
            )
            .exists()
        ),
    )


def known_total(row):
    base = row.input_tokens + row.output_tokens
    cached = row.cached_input_tokens
    reasoning = row.reasoning_tokens
    can_derive = (
        cached.is_not(None)
        & ((cached == 0) | row.cached_input_semantics.in_(("included_in_input", "additional")))
    ) & (
        reasoning.is_not(None)
        & ((reasoning == 0) | row.reasoning_semantics.in_(("included_in_output", "additional")))
    )
    derived = case(
        (
            can_derive,
            base
            + case((row.cached_input_semantics == "additional", cached), else_=0)
            + case((row.reasoning_semantics == "additional", reasoning), else_=0)
            + func.coalesce(row.cache_write_tokens, 0),
        )
    )
    inconsistent = (
        ((row.cached_input_semantics == "included_in_input") & (cached > row.input_tokens))
        | ((row.reasoning_semantics == "included_in_output") & (reasoning > row.output_tokens))
        | (row.total_tokens < base)
        | (derived.is_not(None) & row.total_tokens.is_not(None) & (derived != row.total_tokens))
    )
    return case((inconsistent, null()), else_=func.coalesce(row.total_tokens, derived)), case(
        (inconsistent, "inconsistent"),
        (row.total_tokens.is_not(None), "reported"),
        (derived.is_not(None), "derived"),
        else_="unknown",
    )


def period_rows(owner: UUID, scope: UsageFilter):
    raw = usage_records(owner, scope.project)
    c = raw.c
    window = {
        "partition_by": (c.agent_id, c.usage_source, c.session_id, c.generation),
        "order_by": (c.snapshot_sequence, c.record_id),
    }
    prior = (
        select(
            c.record_id,
            func.lag(c.occurred_at).over(**window).label("previous_at"),
            func.lag(c.snapshot_sequence).over(**window).label("previous_sequence"),
            func.lag(c.provenance).over(**window).label("previous_provenance"),
            *(func.lag(c[field]).over(**window).label(field) for field in TOKENS),
        )
        .where(
            c.grain == "session_snapshot",
            c.occurred_at >= scope.date_from,
            c.occurred_at < scope.date_to,
            c.synthetic == scope.synthetic,
        )
        .subquery()
    )
    report = filter_rows(raw, scope).subquery("filtered_usage")
    row = report.c
    valid_snapshot = (
        (prior.c.previous_at <= row.occurred_at)
        & (prior.c.previous_sequence + 1 == row.snapshot_sequence)
        & prior.c.previous_provenance.in_(("observed", "synthetic"))
    )
    eligible = row.overlap.is_(None) & (row.provenance != "estimated")
    total, origin = known_total(row)
    measures = []
    for field in TOKENS:
        recorded = row[field]
        delta = case((valid_snapshot & (recorded >= prior.c[field]), recorded - prior.c[field]))
        value = case(
            (row.grain == "session_snapshot", delta),
            else_=total if field == "total_tokens" else recorded,
        )
        measures.append(case((eligible, value)).label(f"counted_{field}"))
    return (
        select(
            report,
            *measures,
            eligible.label("eligible"),
            case(
                (row.grain == "session_snapshot", "snapshot_delta"),
                else_=origin,
            ).label("total_origin"),
        )
        .outerjoin(prior, prior.c.record_id == row.record_id)
        .subquery("period_usage")
    )


def metric_columns(rows):
    c = rows.c
    calls = c.grain == "model_call"
    jobs = c.grain == "ai_job"
    return [
        func.count().label("observations"),
        func.count().filter(c.overlap.is_not(None)).label("ambiguous"),
        func.count().filter(calls).label("model_call_records"),
        func.sum(c.observed_calls).filter(c.eligible).label("observed_model_calls"),
        func.count()
        .filter(calls & c.counted_total_tokens.is_not(None))
        .label("model_calls_with_tokens"),
        func.count()
        .filter(calls & c.cost_amount.is_not(None) & c.eligible)
        .label("model_calls_with_receipt"),
        func.count().filter(jobs).label("ai_jobs"),
        func.count().filter(c.grain == "session_snapshot").label("snapshots"),
        func.count(distinct(tuple_(c.agent_id, c.task_id)))
        .filter(c.task_id.is_not(None))
        .label("known_tasks"),
        func.count(distinct(c.agent_id))
        .filter(c.counted_total_tokens.is_not(None))
        .label("agents_with_usage"),
        *(func.sum(c[f"counted_{field}"]).label(field) for field in TOKENS),
        *(func.count(c[f"counted_{field}"]).label(f"known_{field}") for field in TOKENS),
    ]


def summary_for(db: Session, rows) -> dict:
    return counter_values(
        db.execute(select(*metric_columns(rows)).select_from(rows)).mappings().one()
    )


def counter_values(row) -> dict:
    return {
        key: int(value) if value is not None and key in (*TOKENS, "observed_model_calls") else value
        for key, value in row.items()
    }


def grouped(db: Session, rows, key, *, limit: int = 100) -> list[dict]:
    query = (
        select(key.label("key"), *metric_columns(rows))
        .select_from(rows)
        .group_by(key)
        .order_by(key.asc().nulls_last())
        .limit(limit)
    )
    return [counter_values(row) for row in db.execute(query).mappings()]


def time_bucket(db: Session, rows, scope: UsageFilter, bucket: Bucket):
    zone = db.scalar(
        select(literal(True)).where(
            func.pg_timezone_names().table_valued("name").c.name == scope.timezone
        )
    )
    if not zone:
        raise ApiError(422, "unknown_timezone", "Use a PostgreSQL IANA timezone name.")
    if bucket == "hour" and scope.date_to - scope.date_from > timedelta(days=14):
        raise ApiError(422, "hourly_period_limit", "Hourly reports are limited to 14 days.")
    return func.date_trunc(bucket, rows.c.occurred_at, scope.timezone)


def time_series(db: Session, rows, scope: UsageFilter, bucket: Bucket) -> list[dict]:
    key = time_bucket(db, rows, scope, bucket)
    return grouped(db, rows, key, limit=350 if bucket == "hour" else 100)
