from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from agentcore.ai.bridge_provider import permit
from agentcore.ai.budget import BudgetLimits, limits_for
from agentcore.ai.contracts import WireModel
from agentcore.ai.models import BudgetPolicy, ModelPrice
from agentcore.analytics.pricing import PriceInput, PriceView, add_price
from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.db.models import AuditLog
from agentcore.gateway.routes import AdminRead, AdminWrite
from agentcore.patterns.grouping import lock_scope

router = APIRouter(prefix="/api/v1/admin/ai", tags=["ai-budgets"])


class ChangeBudget(WireModel):
    project: str
    limits: BudgetLimits


@router.get("/budgets")
def budget(
    actor: AdminRead,
    db: DbSession,
    project: Annotated[str, Query(max_length=64)],
) -> BudgetLimits:
    return limits_for(db, actor.user.id, project)


@router.post("/budgets")
def change_budget(
    body: ChangeBudget, actor: AdminWrite, db: DbSession, request: Request
) -> BudgetLimits:
    permit(request.app.state.settings, body.project)
    lock_scope(db, actor.user.id, body.project)
    previous = limits_for(db, actor.user.id, body.project).model_dump(mode="json")
    row = db.get(BudgetPolicy, (actor.user.id, body.project))
    if row is None:
        row = BudgetPolicy(owner_id=actor.user.id, project_slug=body.project, limits={})
        db.add(row)
    row.limits = body.limits.model_dump(mode="json")
    db.add(
        AuditLog(
            actor_id=actor.user.id,
            action="ai.budget_changed",
            details={
                "project": body.project,
                "previous": previous,
                "new": row.limits,
                "result": "success",
            },
        )
    )
    db.commit()
    return body.limits


@router.get("/prices")
def prices(actor: AdminRead, db: DbSession) -> list[PriceView]:
    return [
        PriceView.model_validate(item, from_attributes=True)
        for item in db.scalars(
            select(ModelPrice)
            .where(ModelPrice.owner_id == actor.user.id)
            .order_by(ModelPrice.effective_at.desc(), ModelPrice.id)
            .limit(100)
        )
    ]


@router.post("/prices", status_code=201)
def price(body: PriceInput, actor: AdminWrite, db: DbSession) -> PriceInput:
    add_price(db, actor.user.id, body)
    db.add(
        AuditLog(
            actor_id=actor.user.id,
            action="ai.price_added",
            details={
                "provider": body.provider,
                "model": body.model,
                "version": body.version,
                "previous": None,
                "new": body.model_dump(mode="json", exclude={"source"}),
                "result": "success",
            },
        )
    )
    try:
        db.commit()
    except IntegrityError:
        raise ApiError(409, "price_version_exists", "This tariff version already exists.") from None
    return body
