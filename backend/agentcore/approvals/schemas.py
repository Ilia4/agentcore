from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from agentcore.patterns.candidates import CandidateView
from agentcore.registry.manifest import Manifest

Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
Comment = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Reason = Literal[
    "reviewed",
    "different_rules",
    "insufficient_evidence",
    "existing_tool",
    "later",
    "requirements_change",
    "same_purpose",
    "new_evidence",
    "other",
]


class Requirements(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules_reviewed: bool = False
    filtering: ShortText | None = None
    parameters: ShortText | None = None
    units: ShortText | None = None
    currency: ShortText | None = None
    rounding: ShortText | None = None
    nulls: ShortText | None = None
    duplicates: ShortText | None = None
    changes: ShortText | None = None
    constraints: ShortText | None = None
    operator_comment: Comment | None = None


class EvidenceMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_version: int
    evidence_digest: Digest
    expected_decision_id: UUID | None


class MergeTarget(EvidenceMatch):
    candidate_id: UUID


class ProposalDecisionInput(EvidenceMatch):
    action: Literal["approve", "reject", "defer", "request_changes", "merge", "restore"]
    request_key: UUID
    reason: Reason
    comment: Comment | None = None
    requirements: Requirements | None = None
    target: MergeTarget | None = None


class DecisionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    proposal_id: UUID
    publication_id: UUID | None
    actor_id: UUID
    actor_role: str
    project_slug: str
    stage: str
    evidence_version: int
    evidence_digest: str
    version_id: UUID | None
    package_digest: str | None
    action: str
    reason: str
    comment: str | None
    previous_status: str
    new_status: str
    created_at: datetime


class BuildView(BaseModel):
    id: UUID
    status: str
    requirements_revision: int
    requires_reconsideration: bool


class RevisionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    publication_id: UUID | None
    requirements_revision: int
    reason: str
    status: str
    created_at: datetime


class ProposalView(BaseModel):
    id: UUID
    project_slug: str
    approval_mode: str
    group_id: UUID | None
    decision_status: str
    status: str
    evidence_status: Literal["current", "changed", "stale"]
    evidence_version: int
    evidence_digest: str
    last_decision_id: UUID | None
    updated_at: datetime
    candidate: CandidateView | None
    build: BuildView | None
    requirements: Requirements | None
    revision: RevisionView | None = None
    history: list[DecisionView] | None = None


class ProposalPage(BaseModel):
    items: list[ProposalView]
    total: int


class DecisionPage(BaseModel):
    items: list[DecisionView]
    total: int


class PublicationDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["publish", "reject", "request_revision", "rerun_review", "rerun_tests"]
    request_key: UUID
    expected_decision_id: UUID | None
    version_id: UUID
    package_digest: Digest
    reason: Reason
    comment: Comment | None = None
    requirements: Requirements | None = None


class PublicationView(BaseModel):
    id: UUID
    project_slug: str
    proposal_id: UUID
    tool_id: str
    name: str
    version_id: UUID
    version: str
    status: str
    development_status: str
    requirements_revision: int
    evidence_version: int
    evidence_digest: str
    package_digest: str
    last_decision_id: UUID | None
    pipeline_id: UUID | None = None
    test_run_id: UUID | None = None
    created_at: datetime
    checks: dict[str, bool | None]
    blockers: list[str]
    history: list[DecisionView]
    approved_requirements: Requirements | None = None
    revision: RevisionView | None = None


class PublicationPage(BaseModel):
    items: list[PublicationView]
    total: int


class PublicationPackageView(BaseModel):
    digest: str
    version_id: UUID
    created_at: datetime
    manifest: Manifest
    source: str
    previous_version: str | None
    diff: list[str]
    diff_truncated: bool
    test_files: list[str]


class ModeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["manual", "observation", "semi_auto"]


class ModeView(BaseModel):
    project_slug: str
    mode: str
    updated_at: datetime | None
    semi_auto_available: Literal[False] = False
