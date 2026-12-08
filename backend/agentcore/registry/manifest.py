import json
import re
from typing import Annotated, Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

DIALECT = "https://json-schema.org/draft/2020-12/schema"
SLUG = r"^[a-z][a-z0-9_]{1,63}$"
SEMVER = re.compile(
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)
SCHEMA_FIELDS = frozenset(
    {
        "$schema",
        "type",
        "title",
        "description",
        "properties",
        "required",
        "items",
        "additionalProperties",
        "enum",
        "const",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "minProperties",
        "maxProperties",
    }
)


def check_version(value: str) -> None:
    match = SEMVER.fullmatch(value) if len(value) <= 64 else None
    if match is None or any(
        item.isdigit() and len(item) > 1 and item.startswith("0")
        for item in (match.group(1) or "").split(".")
    ):
        raise ValueError("Invalid SemVer.")


def bounded_json(value: JsonValue, *, max_bytes: int, nodes: int, depth: int) -> None:
    stack = [(value, 0)]
    while stack:
        item, level = stack.pop()
        nodes -= 1
        if nodes < 0 or level > depth:
            raise ValueError("JSON exceeds the complexity limit.")
        if isinstance(item, dict):
            stack.extend((child, level + 1) for child in item.values())
            stack.extend((key, level + 1) for key in item)
        elif isinstance(item, list):
            stack.extend((child, level + 1) for child in item)
        elif isinstance(item, str) and "\x00" in item:
            raise ValueError("JSON contains an unsupported character.")
    try:
        if len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode()) > max_bytes:
            raise ValueError("JSON exceeds the size limit.")
    except (UnicodeError, OverflowError):
        raise ValueError("JSON cannot be serialized.") from None


def check_schema(schema: dict[str, JsonValue]) -> None:
    bounded_json(schema, max_bytes=16_384, nodes=600, depth=16)
    if schema.get("$schema") != DIALECT or schema.get("type") != "object":
        raise ValueError("Root schema must be a Draft 2020-12 object.")
    stack: list[tuple[JsonValue, bool]] = [(schema, True)]
    while stack:
        node, root = stack.pop()
        if not isinstance(node, dict) or node.keys() - SCHEMA_FIELDS:
            raise ValueError("Schema uses unsupported keywords or references.")
        if ("$schema" in node and not root) or "type" not in node:
            raise ValueError("Each schema node needs an explicit type.")
        properties = node.get("properties")
        if isinstance(properties, dict):
            if len(properties) > 48:
                raise ValueError("Too many schema properties.")
            stack.extend((child, False) for child in properties.values())
        if "items" in node:
            stack.append((node["items"], False))
        if isinstance(extra := node.get("additionalProperties"), dict):
            stack.append((extra, False))
        if "object" in (node["type"] if isinstance(node["type"], list) else [node["type"]]):
            if "additionalProperties" not in node or node["additionalProperties"] is True:
                raise ValueError("Object schemas must constrain additional properties.")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        raise ValueError("Invalid Draft 2020-12 schema.") from None


def validate_payload(schema: dict[str, JsonValue], payload: JsonValue) -> None:
    check_schema(schema)
    bounded_json(payload, max_bytes=128 * 1024, nodes=12_000, depth=20)
    try:
        Draft202012Validator(schema).validate(payload)
    except ValidationError:
        raise ValueError("Payload does not match its schema.") from None


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


Short = Annotated[str, Field(min_length=1, max_length=128)]
Note = Annotated[str, Field(min_length=1, max_length=600)]
Slug = Annotated[str, Field(pattern=SLUG)]
Permission = Literal["artifacts:read", "artifacts:write", "network:egress"]


class Limits(StrictModel):
    cpu_millicores: int = Field(ge=100, le=2000)
    memory_mib: int = Field(ge=32, le=1024)
    timeout_ms: int = Field(ge=100, le=60_000)


class Dependency(StrictModel):
    name: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
    version: Annotated[str, Field(pattern=r"^[0-9]+(?:\.[0-9]+){1,3}$", max_length=32)]


class Example(StrictModel):
    title: Short
    input: dict[str, JsonValue]
    output: dict[str, JsonValue]


class Manifest(StrictModel):
    schema_version: Literal[1]
    tool_id: Slug
    machine_name: Slug
    name: Short
    version: str = Field(max_length=64)
    description: Note
    purpose: str = Field(min_length=1, max_length=1800)
    category: Slug
    tags: list[Short] = Field(min_length=1, max_length=16)
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue]
    entrypoint: Literal["main:run"]
    dependencies: list[Dependency] = Field(max_length=16)
    required_permissions: list[Permission] = Field(max_length=3)
    resource_limits: Limits
    examples: list[Example] = Field(min_length=1, max_length=4)
    limitations: list[Note] = Field(min_length=1, max_length=10)
    contraindications: list[Note] = Field(min_length=1, max_length=10)
    null_policy: Note
    units: dict[Short, Short] = Field(default_factory=dict, max_length=16)
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    rounding: Note | None = None

    @model_validator(mode="after")
    def validate_contract(self) -> "Manifest":
        check_version(self.version)
        if len({item.name for item in self.dependencies}) != len(self.dependencies):
            raise ValueError("Dependency names must be distinct.")
        if len(set(self.required_permissions)) != len(self.required_permissions):
            raise ValueError("Permissions must be distinct.")
        for example in self.examples:
            validate_payload(self.input_schema, example.input)
            validate_payload(self.output_schema, example.output)
        bounded_json(self.model_dump(mode="json"), max_bytes=48 * 1024, nodes=3500, depth=24)
        return self


if __name__ == "__main__":
    print(json.dumps({"$schema": DIALECT, **Manifest.model_json_schema()}, indent=2))
