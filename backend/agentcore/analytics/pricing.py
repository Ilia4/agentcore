from datetime import datetime
from decimal import Decimal, localcontext
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.ai.contracts import Identifier, WireModel
from agentcore.ai.models import ModelPrice
from agentcore.analytics.usage import UsageRecord
from agentcore.api.errors import ApiError
from agentcore.gateway.events import KNOWN_SECRET
from agentcore.patterns.grouping import lock_scope

Amount = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=8)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class PriceInput(WireModel):
    provider: Identifier
    model: Identifier
    version: Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,40}$")]
    currency: Currency
    input_rate: Amount
    output_rate: Amount
    cached_rate: Amount | None = None
    effective_at: AwareDatetime
    valid_to: AwareDatetime | None = None
    model_version: Annotated[str, Field(pattern=r"^[A-Za-z0-9._+-]{1,80}$")] | None = None
    unit_tokens: Literal[1, 1000, 1000000] = 1000000
    cache_write_rate: Amount | None = None
    reasoning_rate: Amount | None = None
    cached_input_semantics: Literal["included_in_input", "additional"] | None = None
    reasoning_semantics: Literal["included_in_output", "additional"] | None = None
    billing_mode: Literal["metered", "subscription", "local", "free_allowance", "unknown"] = (
        "metered"
    )
    source: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    verified_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def check_period(self) -> "PriceInput":
        if self.valid_to is not None and self.valid_to <= self.effective_at:
            raise ValueError("The tariff period must have a positive length.")
        if KNOWN_SECRET.search(self.model_dump_json()):
            raise ValueError("Tariff metadata contains a credential-like value.")
        return self


class Cost(WireModel):
    status: Literal["billed", "estimated", "unknown", "not_applicable"] = "unknown"
    amount: Decimal | None = None
    currency: str | None = None
    tariff_id: UUID | None = None
    tariff_version: str | None = None
    method: Literal["provider_receipt", "per_token_v1"] | None = None


class PriceView(PriceInput):
    id: UUID
    author_id: UUID | None


def add_price(db: Session, owner: UUID, body: PriceInput) -> ModelPrice:
    lock_scope(db, owner, "model-pricing")
    previous = db.scalar(
        select(ModelPrice)
        .where(
            ModelPrice.owner_id == owner,
            ModelPrice.provider == body.provider,
            ModelPrice.model == body.model,
            ModelPrice.currency == body.currency,
            ModelPrice.model_version.is_not_distinct_from(body.model_version),
        )
        .order_by(ModelPrice.effective_at.desc(), ModelPrice.id.desc())
        .limit(1)
    )
    if previous and (
        body.effective_at <= previous.effective_at
        or (previous.valid_to is not None and body.effective_at < previous.valid_to)
    ):
        raise ApiError(
            409, "price_period_conflict", "The new tariff overlaps an existing tariff period."
        )
    price = ModelPrice(owner_id=owner, author_id=owner, **body.model_dump())
    db.add(price)
    return price


def applicable_prices(
    db: Session,
    owner: UUID,
    provider: str | None,
    model: str | None,
    version: str | None,
    occurred_at: datetime,
    currency: str | None = None,
) -> list[ModelPrice]:
    if provider is None or model is None:
        return []
    query = select(ModelPrice).where(
        ModelPrice.owner_id == owner,
        ModelPrice.provider == provider,
        ModelPrice.model == model,
        ModelPrice.effective_at <= occurred_at,
        ModelPrice.model_version.is_not_distinct_from(version),
    )
    if currency is not None:
        query = query.where(ModelPrice.currency == currency)
    rows = db.scalars(
        query.distinct(ModelPrice.currency).order_by(
            ModelPrice.currency,
            ModelPrice.effective_at.desc(),
            ModelPrice.id.desc(),
        )
    )
    return [price for price in rows if price.valid_to is None or occurred_at < price.valid_to]


def price_for_budget(
    db: Session, owner: UUID, provider: str | None, model: str | None, at: datetime, currency: str
) -> ModelPrice | None:
    rows = applicable_prices(db, owner, provider, model, None, at, currency)
    return rows[0] if rows and rows[0].billing_mode == "metered" else None


def priced_tokens(record: UsageRecord, price: ModelPrice) -> Decimal | None:
    if record.input_tokens is None or record.output_tokens is None:
        return None
    input_tokens, output_tokens = record.input_tokens, record.output_tokens
    extra = Decimal(0)
    for count, source, configured, included, rate, base in (
        (
            record.cached_input_tokens,
            record.cached_input_semantics,
            price.cached_input_semantics,
            "included_in_input",
            price.cached_rate,
            "input",
        ),
        (
            record.reasoning_tokens,
            record.reasoning_semantics,
            price.reasoning_semantics,
            "included_in_output",
            price.reasoning_rate,
            "output",
        ),
    ):
        # A category with its own price requires a measurement, including an explicit zero.
        if count is None and (rate is not None or configured == "additional"):
            return None
        if not count:
            continue
        if source not in {None, "unknown"} and configured is not None and source != configured:
            return None
        semantics = source if source not in {None, "unknown"} else configured
        if semantics == included:
            if count > (input_tokens if base == "input" else output_tokens):
                return None
            if rate is not None:
                if base == "input":
                    input_tokens -= count
                else:
                    output_tokens -= count
        elif semantics != "additional" or rate is None:
            return None
        if rate is not None:
            extra += Decimal(count) * rate
    if price.cache_write_rate is not None:
        if record.cache_write_tokens is None:
            return None
        extra += Decimal(record.cache_write_tokens) * price.cache_write_rate
    elif record.cache_write_tokens:
        return None
    return (
        Decimal(input_tokens) * price.input_rate
        + Decimal(output_tokens) * price.output_rate
        + extra
    ) / price.unit_tokens


def calculate_cost(record: UsageRecord, tariffs: list[ModelPrice]) -> Cost:
    if record.synthetic:
        return Cost()
    if (
        record.cost_status in ("billed", "estimated")
        and record.cost_amount is not None
        and record.currency
    ):
        return Cost(
            status=record.cost_status,
            amount=record.cost_amount,
            currency=record.currency,
            method="provider_receipt",
        )
    if len(tariffs) != 1 or record.grain != "model_call":
        return Cost()
    tariff = tariffs[0]
    result = Cost(tariff_id=tariff.id, tariff_version=tariff.version)
    if tariff.billing_mode in {"local", "subscription"} and tariff.source and tariff.verified_at:
        result.status = "not_applicable"
        return result
    if tariff.billing_mode != "metered" or record.provenance != "observed":
        return result
    with localcontext() as context:
        context.prec = 38
        amount = priced_tokens(record, tariff)
    if amount is None:
        return result
    result.status, result.amount, result.currency, result.method = (
        "estimated",
        amount,
        tariff.currency,
        "per_token_v1",
    )
    return result
