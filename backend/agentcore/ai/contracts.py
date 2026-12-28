from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

Role = Literal["builder", "reviewer", "tester"]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9._:/-]{1,128}$")]
Token = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{43}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Count = Annotated[int, Field(ge=0, le=10_000_000, strict=True)]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BridgeDeclaration(WireModel):
    protocol: Literal[1] = 1
    runtime: Literal["hermes"]
    version: Literal["0.21.5"]
    bridge_version: Literal["0.1.0", "0.2.0", "0.3.0", "0.3.1"]
    model: Identifier | None = None
    provider: Identifier | None = None
    roles: list[Role] = Field(min_length=1, max_length=3)
    parallelism: Literal[1] = 1
    independent_sessions: bool
    structured_output: bool
    usage: bool
    controlled_calls: bool
    cancellation: bool
    restricted_profile: bool
    synthetic: Literal[True] = True


class BridgeKey(WireModel):
    bridge_id: UUID


class Fence(BridgeKey):
    attempt_id: UUID
    lease: Token


class Usage(WireModel):
    source: Literal["synthetic", "unknown"] = "unknown"
    model: Identifier | None = None
    provider: Identifier | None = None
    session_id: Identifier | None = None
    observed_calls: Count | None = None
    input_tokens: Count | None = None
    output_tokens: Count | None = None
    cached_input_tokens: Count | None = None
    reasoning_tokens: Count | None = None
    total_tokens: Count | None = None
    duration_ms: Count | None = None


class Complete(Fence):
    status: Literal["completed", "failed", "cancelled", "unknown"]
    result: dict[str, JsonValue] | None = None
    error: (
        Literal[
            "provider_unavailable",
            "invalid_result",
            "deadline_exceeded",
            "cancelled",
            "usage_unknown",
        ]
        | None
    ) = None
    usage: Usage | None = None


class JobLease(WireModel):
    protocol: Literal[1] = 1
    job_id: UUID
    attempt_id: UUID
    bridge_id: UUID
    pipeline_id: UUID
    build_request_id: UUID
    role: Role
    lease: Token
    deadline: datetime
    payload: dict[str, JsonValue]
    synthetic: Literal[True] = True


class JobView(WireModel):
    job_id: UUID
    attempt_id: UUID
    status: str
    cancel_requested: bool
    lease_expires_at: datetime | None
    error: str | None


class ClaimView(WireModel):
    job: JobLease | None


class BridgeView(WireModel):
    id: UUID
    agent_id: UUID
    project: str
    name: str
    enabled: bool
    online: bool
    last_heartbeat: datetime
    declaration: BridgeDeclaration
    verified: dict[str, bool]
    assignments: list[Role]
    running: int
    completed: int
    last_error: str | None
