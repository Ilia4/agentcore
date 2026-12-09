import ast
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from agentcore.ai.contracts import WireModel
from agentcore.api.errors import ApiError
from agentcore.approvals.schemas import Requirements

RULES = frozenset(
    {
        "filtering",
        "parameters",
        "units",
        "currency",
        "rounding",
        "nulls",
        "duplicates",
        "constraints",
        "changes",
    }
)
EDGE_CASES = (
    "empty_input",
    "missing_column",
    "invalid_type",
    "null",
    "nan",
    "duplicates",
    "negative",
    "zero",
    "precision",
    "order",
    "overflow",
    "invalid_parameters",
)
Label = Annotated[str, StringConstraints(min_length=1, max_length=400, strip_whitespace=True)]
ParameterName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,47}$")]


class GeneralizedParameter(WireModel):
    name: ParameterName
    description: Label


class GeneralizationPlan(WireModel):
    parameters: Annotated[list[GeneralizedParameter], Field(min_length=1, max_length=24)]
    rules: Annotated[dict[str, Label], Field(max_length=9)]
    edge_cases: dict[str, Literal["documented", "proposed_test", "not_applicable"]]


def rules_for(requirements: Requirements) -> dict[str, str]:
    return {
        name: value
        for name, value in requirements.model_dump(exclude_none=True).items()
        if name in RULES and isinstance(value, str)
    }


def target_tool_id(proposal: UUID) -> str:
    return "generated_" + proposal.hex[:24]


def draft_version(requirements_revision: int, number: int) -> str:
    return f"{requirements_revision}.0.{number - 1}"


def filter_literals(source: str) -> frozenset[str]:
    return frozenset(
        item.value
        for comparison in ast.walk(ast.parse(source))
        if isinstance(comparison, ast.Compare)
        for operand in comparison.comparators
        for item in ast.walk(operand)
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    )


def require_filter_rule(sources: list[str], requirements: Requirements) -> None:
    filters = {values for source in sources if (values := filter_literals(source))}
    if len(filters) > 1 and not requirements.filtering:
        raise ApiError(
            409,
            "generalization_clarification_required",
            "The examples have different fixed filter values. Approve an explicit filter.",
        )


def validate_plan(plan: GeneralizationPlan, requirements: Requirements) -> None:
    if plan.rules != rules_for(requirements):
        raise ApiError(422, "builder_rule_conflict", "Builder did not preserve the approved rules.")
    if set(plan.edge_cases) != set(EDGE_CASES):
        raise ApiError(
            422, "builder_edge_cases_missing", "Builder must describe each known boundary case."
        )
    names = {param.name for param in plan.parameters}
    if len(names) != len(plan.parameters):
        raise ApiError(
            422, "builder_parameters_conflict", "Generalized parameters must be distinct."
        )
