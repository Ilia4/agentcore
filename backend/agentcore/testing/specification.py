import json
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field, JsonValue, model_validator

from agentcore.registry.manifest import StrictModel, bounded_json, check_version

Category = Literal[
    "normal",
    "boundary",
    "empty_input",
    "invalid_input",
    "null_handling",
    "duplicates",
    "numerical_precision",
    "business_rules",
    "regression",
    "determinism",
    "performance",
    "security",
]
Source = Literal["builder", "tester", "human", "synthetic_fixture", "regression"]
OracleMethod = Literal["manual", "reference_algorithm", "fixture", "invariant", "formula"]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Title = Annotated[str, Field(min_length=1, max_length=128)]
Description = Annotated[str, Field(min_length=1, max_length=600)]
Object = dict[str, JsonValue]


class Exact(StrictModel):
    comparison: Literal["exact"]
    expected: Object


class Numeric(StrictModel):
    comparison: Literal["numeric"]
    expected: Object
    absolute: float = Field(default=0, ge=0, le=1_000_000)
    relative: float = Field(default=0, ge=0, le=1)

    @model_validator(mode="after")
    def require_tolerance(self) -> "Numeric":
        if self.absolute == self.relative == 0:
            raise ValueError("Numeric comparisons require a positive tolerance.")
        return self


class ExpectedError(StrictModel):
    comparison: Literal["error"]
    expected_error: Literal["invalid_parameters", "domain_error"]


class Invariant(StrictModel):
    field: Identifier
    rule: Literal["is_null", "non_negative", "non_empty", "unique_items", "sorted_ascending"]


class Invariants(StrictModel):
    comparison: Literal["invariants"]
    invariants: list[Invariant] = Field(min_length=1, max_length=8)


Comparison = Annotated[
    Exact | Numeric | ExpectedError | Invariants, Field(discriminator="comparison")
]


class ProposedCase(StrictModel):
    test_id: Identifier
    name: Title
    description: Description
    category: Category
    input: Object
    assertion: Comparison
    timeout_ms: int = Field(ge=100, le=30_000)
    mandatory: bool
    oracle_method: OracleMethod
    oracle_rationale: Description

    @model_validator(mode="after")
    def check_payload(self) -> "ProposedCase":
        bounded_json(self.model_dump(mode="json"), max_bytes=8192, nodes=1000, depth=16)
        return self


class TestCase(ProposedCase):
    __test__ = False

    schema_version: Literal[1] = 1
    suite_id: Identifier
    source: Source
    tool_version: str = Field(max_length=64)
    package_digest: Digest
    oracle_status: Literal["unverified", "verified"] = "unverified"
    oracle_evidence: Digest | None = None
    visibility: Literal["diagnostic", "control"] = "control"
    predecessor: Digest | None = None

    @model_validator(mode="after")
    def check_provenance(self) -> "TestCase":
        check_version(self.tool_version)
        if (self.oracle_status == "verified") != (self.oracle_evidence is not None):
            raise ValueError("Verification requires evidence.")
        if self.source == "builder" and self.oracle_status == "verified":
            raise ValueError("Builder tests are not independent.")
        if (self.source == "regression") != (self.predecessor is not None):
            raise ValueError("Regression cases require a predecessor digest.")
        return self


def content_digest(value: Object) -> str:
    data = json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    return sha256(data.encode()).hexdigest()


class TestSuite(StrictModel):
    __test__ = False

    schema_version: Literal[1] = 1
    suite_id: Identifier
    version: int = Field(ge=1)
    tool_version: str = Field(max_length=64)
    package_digest: Digest
    requirements_revision: int = Field(ge=1)
    evidence_digest: Digest
    predecessor: Digest | None = None
    required_categories: list[Category] = Field(min_length=1, max_length=12)
    comparison_policy: Literal["agentcore-testing-v1"] = "agentcore-testing-v1"
    cases: list[TestCase] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def check_suite(self) -> "TestSuite":
        check_version(self.tool_version)
        if (self.version > 1) != (self.predecessor is not None):
            raise ValueError("A suite revision requires a predecessor digest.")
        if len({case.test_id for case in self.cases}) != len(self.cases):
            raise ValueError("Duplicate test ID.")
        if len(set(self.required_categories)) != len(self.required_categories):
            raise ValueError("Duplicate required category.")
        if any(
            (case.suite_id, case.package_digest, case.tool_version)
            != (self.suite_id, self.package_digest, self.tool_version)
            for case in self.cases
        ):
            raise ValueError("Test case binding does not match the suite.")
        covered = {
            case.category for case in self.cases if case.mandatory and case.source != "builder"
        }
        if set(self.required_categories) - covered:
            raise ValueError("Required categories need independent mandatory cases.")
        bounded_json(self.model_dump(mode="json"), max_bytes=96 * 1024, nodes=16_000, depth=22)
        return self

    @property
    def digest(self) -> str:
        return content_digest(self.model_dump(mode="json"))

    @property
    def unverified_mandatory(self) -> list[str]:
        return [
            case.test_id
            for case in self.cases
            if case.mandatory and case.oracle_status != "verified"
        ]
