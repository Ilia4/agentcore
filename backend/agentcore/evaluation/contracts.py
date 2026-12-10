from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from agentcore.gateway.registry import PROJECT_PATTERN
from agentcore.registry.manifest import StrictModel, bounded_json, check_schema
from agentcore.testing.specification import Comparison, Identifier, Object, OracleMethod, Title

Source = Literal["synthetic", "approved"]
Purpose = Literal["development", "holdout", "uncovered"]
Tool = Literal["aggregate_table", "compare_columns", "merge_tables"]
ProjectSlug = Annotated[str, Field(pattern=PROJECT_PATTERN)]
Status = Literal["draft", "frozen", "archived"]
Constraints = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=240)]], Field(max_length=8)
]


class TaskInput(StrictModel):
    task_key: Identifier
    name: Title
    category: Literal["aggregation", "comparison", "join", "other"]
    family: Identifier
    difficulty: Literal["basic", "intermediate", "advanced"]
    prompt: str = Field(min_length=1, max_length=2400)
    input: Object
    output_schema: Object | None = None
    assertion: Comparison
    oracle_version: Identifier
    oracle_method: OracleMethod
    oracle_note: str = Field(min_length=1, max_length=600)
    coverage: Tool | None = None
    constraints: Constraints = Field(default_factory=list)
    unordered_fields: list[Identifier] = Field(default_factory=list, max_length=8)
    required_fields: list[Identifier] = Field(default_factory=list, max_length=32)
    units: dict[Identifier, Annotated[str, Field(min_length=1, max_length=32)]] = Field(
        default_factory=dict, max_length=16
    )
    seed: int | None = Field(default=None, ge=0, le=2**32 - 1)
    timeout_seconds: int = Field(default=30, ge=1, le=180)
    max_model_calls: int = Field(default=1, ge=1, le=20)
    max_tokens: int = Field(default=3000, ge=1, le=100_000)
    source: Source

    @model_validator(mode="after")
    def bounded(self) -> "TaskInput":
        bounded_json(self.model_dump(mode="json"), max_bytes=16_384, nodes=2000, depth=16)
        if self.output_schema is not None:
            check_schema(self.output_schema)
        return self


class SuiteInput(StrictModel):
    name: Title
    description: str = Field(min_length=1, max_length=1000)
    purpose: Purpose
    source: Source
    constraints: Constraints = Field(default_factory=list)
    tasks: list[TaskInput] = Field(min_length=1, max_length=60)

    @model_validator(mode="after")
    def validate_suite(self) -> "SuiteInput":
        if len({task.task_key for task in self.tasks}) != len(self.tasks):
            raise ValueError("Benchmark task keys must be unique within a version.")
        if any(task.source != self.source for task in self.tasks):
            raise ValueError("Benchmark task source must match the suite.")
        if any((task.coverage is None) != (self.purpose == "uncovered") for task in self.tasks):
            raise ValueError("Uncovered tasks require a separate benchmark suite.")
        bounded_json(self.model_dump(mode="json"), max_bytes=240 * 1024, nodes=36_000, depth=20)
        return self


class SuiteCreate(SuiteInput):
    project_slug: ProjectSlug

    @model_validator(mode="after")
    def validate_cohort(self) -> "SuiteCreate":
        if self.project_slug.startswith("synthetic-") != (self.source == "synthetic"):
            raise ValueError("Benchmark source must match its project cohort.")
        return self


class BenchmarkSuiteView(StrictModel):
    id: UUID
    series_id: UUID
    owner_id: UUID
    author_id: UUID
    project_slug: str
    name: str
    description: str
    purpose: Purpose
    source: Source
    status: Status
    version: int
    task_count: int
    digest: str
    constraints: list[str]
    categories: list[str]
    created_at: datetime


class BenchmarkTaskView(StrictModel):
    id: UUID
    suite_id: UUID
    version: int
    task_key: str
    name: str
    category: str
    family: str
    difficulty: str
    coverage: Tool | None
    source: Source
    input_digest: str
    digest: str


class TaskDetails(BenchmarkTaskView):
    prompt: str
    input: dict[str, JsonValue]
    output_schema: dict[str, JsonValue] | None
    timeout_seconds: int


class BenchmarkSuitePage(StrictModel):
    items: list[BenchmarkSuiteView]
    total: int
