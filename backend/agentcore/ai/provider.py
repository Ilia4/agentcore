from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy.orm import Session

from agentcore.ai.contracts import Role, Usage
from agentcore.ai.models import AIJob


@dataclass(frozen=True)
class JobSpec:
    owner_id: UUID
    project: str
    pipeline_id: UUID
    build_request_id: UUID
    bridge_id: UUID
    role: Role
    deadline: datetime
    payload: dict[str, JsonValue]


class AgentProvider(Protocol):
    def create_job(self, db: Session, spec: JobSpec) -> AIJob: ...
    def result(self, db: Session, job_id: UUID) -> AIJob | None: ...


@dataclass(frozen=True)
class SyntheticAnswer:
    output: dict[str, JsonValue]
    usage: Usage


class FakeAgentProvider:
    """Explicit local fixture. No model connection occurs."""

    def __init__(self, answers: dict[str, SyntheticAnswer]):
        self.answers = answers

    def execute(self, scenario: str) -> SyntheticAnswer:
        value = self.answers[scenario]
        if value.usage.source != "synthetic":
            raise ValueError("Fake results require synthetic telemetry")
        return value
