import csv
import io
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import Field, JsonValue
from pydantic_core import to_jsonable_python
from sqlalchemy import func, select

from agentcore.ai.contracts import WireModel
from agentcore.ai.models import ModelPrice
from agentcore.analytics.aggregation import (
    Bucket,
    UsageFilter,
    grouped,
    period_rows,
    summary_for,
    time_series,
)
from agentcore.analytics.build_costs import pipeline_cost, pipeline_page, skill_cost
from agentcore.analytics.economics import SimulationInput, SimulationResult, economics, simulate
from agentcore.analytics.pricing import PriceView
from agentcore.analytics.report_money import TariffTimeline, report_money
from agentcore.analytics.usage import TOKENS, UsageRecord
from agentcore.api.errors import ApiError
from agentcore.compute.models import ToolExecution
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, Event
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import AdminRead
from agentcore.identity.sessions import Authenticated, CsrfProtected
from agentcore.jobs.models import Job
from agentcore.registry.models import Skill

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


class ReportQuery(UsageFilter):
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=10_000)
    bucket: Bucket = "day"


class ReportEnvelope(WireModel):
    unit: Literal["tokens"] = "tokens"
    coverage_scope: Literal["received_records"] = "received_records"
    global_coverage: None = None
    complete_tasks: None = None
    method: Literal["usage_v1"] = "usage_v1"
    filters: ReportQuery
    data: dict[str, JsonValue]


Report = Annotated[ReportQuery, Query()]
Group = Literal[
    "agent",
    "bridge",
    "provider",
    "model",
    "role",
    "purpose",
    "project",
    "task",
    "pipeline",
    "skill-version",
]
GROUP_FIELDS: dict[Group, str] = {
    "agent": "agent_id",
    "bridge": "bridge_id",
    "provider": "provider",
    "model": "model",
    "role": "role",
    "purpose": "purpose",
    "project": "project",
    "task": "task_id",
    "pipeline": "pipeline_id",
    "skill-version": "skill_version",
}


def envelope(scope: ReportQuery, data: dict) -> ReportEnvelope:
    return ReportEnvelope(filters=scope, data=to_jsonable_python(data))


def overview_data(db: DbSession, owner: UUID, scope: ReportQuery, rows) -> dict:
    totals = summary_for(db, rows)
    money, truncated = report_money(db, TariffTimeline(db, owner, scope), rows)
    totals["money"] = money.get(None, {"known": 0, "by_currency": {}})
    totals["money_truncated"] = truncated
    totals["unknown_total_tokens"] = totals["observations"] - totals["known_total_tokens"]
    totals["unknown_cost"] = totals["observations"] - totals["money"]["known"]
    return totals


@router.get("/overview")
@router.get("/coverage")
def overview(actor: Authenticated, db: DbSession, scope: Report) -> ReportEnvelope:
    owner = actor.user.id
    return envelope(scope, overview_data(db, owner, scope, period_rows(owner, scope)))


def dated_rows(db: DbSession, owner: UUID, scope: ReportQuery) -> list[dict]:
    rows = period_rows(owner, scope)
    series = time_series(db, rows, scope, scope.bucket)
    key = func.date_trunc(scope.bucket, rows.c.occurred_at, scope.timezone)
    money, truncated = report_money(db, TariffTimeline(db, owner, scope), rows, key)
    for line in series:
        line["money"] = money.get(line["key"], {"known": 0, "by_currency": {}})
        line["money_truncated"] = truncated
    return series


@router.get("/tokens/timeseries")
def tokens_time(actor: Authenticated, db: DbSession, scope: Report) -> ReportEnvelope:
    return envelope(scope, {"items": dated_rows(db, actor.user.id, scope)})


@router.get("/tokens/by-{dimension}")
def tokens_group(
    dimension: Group, actor: Authenticated, db: DbSession, scope: Report
) -> ReportEnvelope:
    owner = actor.user.id
    rows = period_rows(owner, scope)
    key = rows.c[GROUP_FIELDS[dimension]]
    items = grouped(db, rows, key, limit=scope.limit)
    money, truncated = report_money(db, TariffTimeline(db, owner, scope), rows, key)
    for item in items:
        item["money"] = money.get(item["key"], {"known": 0, "by_currency": {}})
        item["money_truncated"] = truncated
    if dimension == "agent":
        names = dict(
            (item.id, item.name)
            for item in db.scalars(
                select(Agent).where(
                    Agent.owner_id == owner,
                    Agent.id.in_([item["key"] for item in items if item["key"] is not None]),
                )
            )
        )
        for item in items:
            item["label"] = names.get(item["key"])
    return envelope(scope, {"items": items})


@router.get("/usage")
def usage(actor: Authenticated, db: DbSession, scope: Report) -> ReportEnvelope:
    owner = actor.user.id
    rows = period_rows(owner, scope)
    total = db.scalar(select(func.count()).select_from(rows)) or 0
    timeline = TariffTimeline(db, owner, scope)
    query = (
        select(rows)
        .order_by(rows.c.occurred_at.desc(), rows.c.record_id)
        .limit(scope.limit)
        .offset(scope.offset)
    )
    return envelope(
        scope,
        {
            "total": total,
            "items": [
                {
                    **UsageRecord.model_validate(row._mapping).model_dump(mode="json"),
                    "cost": timeline.cost(row).model_dump(mode="json"),
                    "total_origin": row.total_origin,
                    "counted_total_tokens": row.counted_total_tokens,
                    "included_in_totals": row.eligible,
                }
                for row in db.execute(query)
            ],
        },
    )


@router.get("/pipelines")
def pipelines(actor: Authenticated, db: DbSession, scope: Report) -> ReportEnvelope:
    return envelope(
        scope, pipeline_page(db, actor.user.id, scope, min(scope.limit, 25), scope.offset)
    )


@router.get("/pipelines/{identity}")
def pipeline(identity: UUID, actor: Authenticated, db: DbSession, scope: Report) -> ReportEnvelope:
    return envelope(scope, pipeline_cost(db, actor.user.id, identity, scope))


@router.get("/skills")
def skills(actor: Authenticated, db: DbSession, scope: Report) -> ReportEnvelope:
    query = select(Skill).where(
        Skill.owner_id == actor.user.id, Skill.project_slug.like("synthetic-%") == scope.synthetic
    )
    if scope.project is not None:
        query = query.where(Skill.project_slug == scope.project)
    if scope.skill_id is not None:
        query = query.where(Skill.id == scope.skill_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = [
        {"id": row.id, "tool_id": row.tool_id, "project": row.project_slug, "enabled": row.enabled}
        for row in db.scalars(
            query.order_by(Skill.tool_id, Skill.id).limit(scope.limit).offset(scope.offset)
        )
    ]
    return envelope(scope, {"total": total, "items": items})


@router.get("/skills/{identity}/economics")
def skill(identity: UUID, actor: Authenticated, db: DbSession, scope: Report) -> ReportEnvelope:
    owner = actor.user.id
    return envelope(
        scope,
        {
            "costs": skill_cost(db, owner, identity, scope),
            "economics": economics(db, owner, scope, identity),
        },
    )


@router.get("/economics")
def project_economics(actor: Authenticated, db: DbSession, scope: Report) -> ReportEnvelope:
    return envelope(scope, economics(db, actor.user.id, scope))


@router.post("/economics/simulation")
def sim(body: SimulationInput, actor: CsrfProtected, db: DbSession) -> SimulationResult:
    rate_limit(db, subject=str(actor.user.id), action="analytics_simulation", maximum=90)
    db.commit()
    return simulate(body)


@router.get("/pricing")
def price_catalog(actor: AdminRead, db: DbSession, scope: Report) -> ReportEnvelope:
    query = select(ModelPrice).where(ModelPrice.owner_id == actor.user.id)
    for field in ("provider", "model", "currency"):
        if (value := getattr(scope, field)) is not None:
            query = query.where(getattr(ModelPrice, field) == value)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    prices = db.scalars(
        query.order_by(ModelPrice.effective_at.desc(), ModelPrice.id)
        .limit(scope.limit)
        .offset(scope.offset)
    )
    return envelope(
        scope,
        {
            "total": total,
            "items": [
                PriceView.model_validate(row, from_attributes=True).model_dump(mode="json")
                for row in prices
            ],
        },
    )


@router.get("/agents/{identity}")
def agent(identity: UUID, actor: Authenticated, db: DbSession, scope: Report) -> ReportEnvelope:
    owner = actor.user.id
    candidate = db.scalar(select(Agent).where(Agent.id == identity, Agent.owner_id == owner))
    if candidate is None or (scope.project is not None and candidate.project_slug != scope.project):
        raise ApiError(
            404, "analytics_agent_not_found", "Agent was not found in this report scope."
        )
    scoped = scope.model_copy(update={"agent_id": identity})
    rows = period_rows(owner, scoped)
    events = db.scalar(
        select(func.count())
        .select_from(Event)
        .where(
            Event.agent_id == identity,
            Event.project_slug.is_not_distinct_from(candidate.project_slug),
            Event.event_type == "tool.searched",
            Event.occurred_at >= scope.date_from,
            Event.occurred_at < scope.date_to,
        )
    )
    successful = db.scalar(
        select(func.count())
        .select_from(ToolExecution)
        .join(Job, Job.id == ToolExecution.job_id)
        .where(
            ToolExecution.owner_id == owner,
            ToolExecution.agent_id == identity,
            ToolExecution.project_slug == candidate.project_slug,
            Job.status == "succeeded",
            ToolExecution.finished_at >= scope.date_from,
            ToolExecution.finished_at < scope.date_to,
        )
    )
    same_cohort = scope.synthetic == bool(
        candidate.project_slug and candidate.project_slug.startswith("synthetic-")
    )
    return envelope(
        scoped,
        {
            "label": candidate.name,
            "project": candidate.project_slug,
            "usage": overview_data(db, owner, scoped, rows),
            "models": grouped(db, rows, rows.c.model),
            "series": time_series(db, rows, scoped, scope.bucket),
            "tool_searches_for_period": events if same_cohort else None,
            "tool_executions_for_period": successful if same_cohort else None,
        },
    )


def csv_value(value) -> str:
    if value is None:
        return ""
    text = str(value)
    if isinstance(value, str) and text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


@router.get("/export/{kind}", response_model=None, responses={200: {"content": {"text/csv": {}}}})
def export(
    kind: Literal["csv", "json"], actor: Authenticated, db: DbSession, scope: Report
) -> Response:
    items = dated_rows(db, actor.user.id, scope)
    # Export contains anonymous series, never identifiers or provider-provided labels.
    filename = {
        "Content-Disposition": f'attachment; filename="agentcore-usage.{kind}"',
        "Cache-Control": "no-store",
    }
    if kind == "json":
        safe_scope = ReportQuery(
            date_from=scope.date_from,
            date_to=scope.date_to,
            timezone=scope.timezone,
            bucket=scope.bucket,
            synthetic=scope.synthetic,
        )
        return Response(
            envelope(safe_scope, {"items": items, "filters_anonymized": True}).model_dump_json(),
            media_type="application/json",
            headers=filename,
        )
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    keys = (
        "key",
        "observations",
        "observed_model_calls",
        "ai_jobs",
        *TOKENS,
        "known_total_tokens",
        "ambiguous",
    )
    writer.writerow(["synthetic", *keys])
    writer.writerows([scope.synthetic, *(csv_value(row[key]) for key in keys)] for row in items)
    return Response(stream.getvalue(), media_type="text/csv", headers=filename)
