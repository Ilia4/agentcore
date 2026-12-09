from typing import Annotated, Literal

from pydantic import Field, JsonValue, StringConstraints, TypeAdapter, ValidationError

from agentcore.ai.contracts import WireModel
from agentcore.api.errors import ApiError
from agentcore.builder.generalization import GeneralizationPlan

Text = Annotated[str, StringConstraints(min_length=1, max_length=1500, strip_whitespace=True)]
NoteList = Annotated[list[Text], Field(max_length=16)]


class BuildPackage(WireModel):
    kind: Literal["package"]
    name: Text
    purpose: Text
    algorithm: Text
    parameterization: Text
    preserved_rules: NoteList
    assumptions: NoteList
    limitations: NoteList
    dependency_justification: NoteList
    required_permissions: NoteList
    test_scenarios: NoteList
    plan: GeneralizationPlan
    files: Annotated[dict[str, str], Field(min_length=5, max_length=12)]


class Clarification(WireModel):
    kind: Literal["clarification"]
    questions: Annotated[list[Text], Field(min_length=1, max_length=8)]


BUILDER_RESULT = TypeAdapter(Annotated[BuildPackage | Clarification, Field(discriminator="kind")])


def parse_builder(value: dict[str, JsonValue]) -> BuildPackage | Clarification:
    try:
        return BUILDER_RESULT.validate_python(value)
    except ValidationError:
        raise ApiError(
            422, "builder_result_invalid", "Builder output does not match the response schema."
        ) from None
