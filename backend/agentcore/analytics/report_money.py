from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.ai.models import ModelPrice
from agentcore.analytics.aggregation import UsageFilter
from agentcore.analytics.pricing import Cost, calculate_cost
from agentcore.analytics.usage import UsageRecord

MAX_COST_ROWS = 2000


class TariffTimeline:
    def __init__(self, db: Session, owner: UUID, scope: UsageFilter):
        self.by_model: dict[tuple[str, str, str | None], dict[str, list[ModelPrice]]] = defaultdict(
            lambda: defaultdict(list)
        )
        if scope.synthetic:
            return
        query = select(ModelPrice).where(
            ModelPrice.owner_id == owner, ModelPrice.effective_at < scope.date_to
        )
        for field in ("provider", "model", "currency"):
            if (value := getattr(scope, field)) is not None:
                query = query.where(getattr(ModelPrice, field) == value)
        for price in db.scalars(query.order_by(ModelPrice.effective_at, ModelPrice.id)):
            self.by_model[price.provider, price.model, price.model_version][price.currency].append(
                price
            )

    def cost(self, row) -> Cost:
        if row.synthetic or not row.eligible:
            return Cost()
        if row.total_origin == "inconsistent" and row.cost_status != "billed":
            return Cost()
        record = UsageRecord.model_validate(row._mapping)
        choices = []
        if record.provider and record.model and not record.cost_amount:
            for rates in self.by_model.get(
                (record.provider, record.model, record.model_version), {}
            ).values():
                index = bisect_right(
                    rates, record.occurred_at, key=lambda price: price.effective_at
                )
                if index:
                    rate = rates[index - 1]
                    if rate.valid_to is None or record.occurred_at < rate.valid_to:
                        choices.append(rate)
        return calculate_cost(record, choices)


def report_money(
    db: Session, timeline: TariffTimeline, rows, key=None
) -> tuple[dict[Any, dict], bool]:
    columns = [rows]
    if key is not None:
        columns.append(key.label("cost_key"))
    observations = db.execute(
        select(*columns)
        .order_by(rows.c.occurred_at.desc(), rows.c.record_id)
        .limit(MAX_COST_ROWS + 1)
    ).all()
    amounts: dict[Any, dict] = defaultdict(lambda: {"known": 0, "by_currency": {}})
    for row in observations[:MAX_COST_ROWS]:
        cost = timeline.cost(row)
        if cost.amount is None or cost.currency is None:
            continue
        report = amounts[row.cost_key if key is not None else None]
        report["known"] += 1
        currency = report["by_currency"].setdefault(cost.currency, {})
        currency[cost.status] = currency.get(cost.status, Decimal(0)) + cost.amount
    return amounts, len(observations) > MAX_COST_ROWS
