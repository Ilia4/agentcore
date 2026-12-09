from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal, Protocol, get_args

from pydantic import AwareDatetime, Field

from agentcore.registry.manifest import StrictModel
from agentcore.testing.specification import Digest, Identifier, Object

Mode = Literal["disabled", "trusted_fixture", "isolated"]
Diagnostic = Literal[
    "secrets",
    "host_files",
    "network",
    "service_sockets",
    "cpu",
    "memory",
    "processes",
    "disk",
    "timeout",
    "cancellation",
    "descendant_cleanup",
    "output",
    "input",
    "parallelism",
    "temporary_cleanup",
    "sequential_isolation",
    "project_isolation",
    "non_root",
    "read_only",
]
REQUIRED_DIAGNOSTICS: frozenset[Diagnostic] = frozenset(get_args(Diagnostic))
SANDBOX_POLICY: Literal["agentcore-sandbox-v1"] = "agentcore-sandbox-v1"


class SandboxLimits(StrictModel):
    cpu_count: Literal[1] = 1
    memory_mib: int = Field(default=512, ge=128, le=512)
    pids: int = Field(default=32, ge=1, le=32)
    time_ms: int = Field(default=30_000, ge=100, le=30_000)
    scratch_mib: int = Field(default=32, ge=1, le=32)
    stdout_bytes: int = Field(default=65_536, ge=1024, le=65_536)
    stderr_bytes: int = Field(default=65_536, ge=1024, le=65_536)
    input_bytes: int = Field(default=8192, ge=1024, le=8192)
    output_bytes: int = Field(default=32_768, ge=1024, le=32_768)
    parallelism: int = Field(default=1, ge=1, le=4)


class Environment(StrictModel):
    sandbox_id: Identifier
    isolation: Literal["firecracker-kvm"]
    supervisor_version: Identifier
    image_digest: Digest
    configuration_digest: Digest
    policy_version: Literal["agentcore-sandbox-v1"] = SANDBOX_POLICY
    limits: SandboxLimits


class Verification(StrictModel):
    environment: Environment
    verification_id: Identifier
    verified_at: AwareDatetime
    expires_at: AwareDatetime
    decision: Literal["approved", "revoked", "pending"]
    diagnostics: dict[Diagnostic, bool]

    def permits(self, environment: Environment, now: datetime) -> bool:
        return (
            self.environment == environment
            and self.decision == "approved"
            and self.verified_at <= now < self.expires_at
            and self.diagnostics.keys() == REQUIRED_DIAGNOSTICS
            and all(self.diagnostics.values())
        )


class Invocation(StrictModel):
    package_digest: Digest
    # Only the entry point is supplied. The Supervisor never imports generated tests.
    source: Annotated[str, Field(min_length=1, max_length=65_536)]
    parameters: Object
    timeout_ms: int = Field(ge=100, le=30_000)


class Observation(StrictModel):
    status: Literal[
        "succeeded",
        "domain_error",
        "timeout",
        "resource_limit",
        "cancelled",
        "infrastructure_error",
    ]
    actual: Object | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    cpu_ms: int | None = Field(default=None, ge=0)
    peak_memory_bytes: int | None = Field(default=None, ge=0)


class SandboxBackend(Protocol):
    """Trusted Supervisor boundary. An implementation must enforce limits at launch and stop."""

    @property
    def environment(self) -> Environment: ...

    def execute(self, invocation: Invocation, stop: Callable[[], bool]) -> Observation: ...


def unavailable_reason(mode: Mode) -> str:
    return {
        "disabled": "execution_disabled",
        "trusted_fixture": "generated_packages_excluded",
        "isolated": "isolated_supervisor_unavailable",
    }[mode]
