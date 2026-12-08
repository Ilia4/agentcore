from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue, field_validator

from agentcore.registry.manifest import StrictModel

Status = Literal["queued", "running", "succeeded", "failed", "timed_out", "cancelled"]
ErrorCode = Literal[
    "invalid_parameters",
    "tool_unavailable",
    "permission_denied",
    "integrity_failed",
    "execution_timeout",
    "resource_limit",
    "invalid_output",
    "execution_failed",
    "sandbox_unavailable",
    "cancelled",
]

ERROR_MESSAGES = {
    "invalid_parameters": "Parameters do not match the tool contract.",
    "tool_unavailable": "This exact tool version is unavailable.",
    "permission_denied": "Execution authorization is no longer valid.",
    "integrity_failed": "The package did not pass verification.",
    "execution_timeout": "The execution time limit expired.",
    "resource_limit": "A runner output limit was exceeded.",
    "invalid_output": "The tool did not return valid structured output.",
    "execution_failed": "The execution did not complete successfully.",
    "sandbox_unavailable": "The required execution mode is unavailable.",
    "cancelled": "Execution was cancelled.",
}


class ExecuteInput(StrictModel):
    task_id: UUID
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    parameters: dict[str, JsonValue]
    expected_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    input_artifacts: list[UUID] = Field(default_factory=list, max_length=8)

    # FastAPI validates decoded JSON as Python objects. UUIDs accept canonical JSON strings.
    @field_validator("task_id", mode="before")
    @classmethod
    def parse_task(cls, value: UUID | str) -> UUID:
        return UUID(value) if isinstance(value, str) else value

    @field_validator("input_artifacts", mode="before")
    @classmethod
    def parse_artifacts(cls, value):
        if isinstance(value, list):
            return [UUID(item) if isinstance(item, str) else item for item in value]
        return value


class SafeError(StrictModel):
    code: str
    message: str


class ExecutionView(StrictModel):
    execution_id: UUID
    job_id: UUID
    task_id: UUID
    agent_id: UUID | None
    project: str
    source: str
    tool_id: str
    version: str
    package_digest: str
    status: str
    result: dict[str, JsonValue] | None
    error: SafeError | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    queue_wait_ms: int | None
    duration_ms: int | None
    total_duration_ms: int | None
    cpu_ms: int | None
    peak_memory_bytes: int | None
    payload_expired: bool
    attempts: int
    output_validated: bool | None
    related_model_call_ids: list[UUID] | None = None


class ExecutionPage(StrictModel):
    items: list[ExecutionView]
    total: int
