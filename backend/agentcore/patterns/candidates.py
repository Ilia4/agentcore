from itertools import combinations
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentcore.config import Settings
from agentcore.gateway.usage_models import ModelCall
from agentcore.patterns.ast_features import digest
from agentcore.patterns.evidence import Member, confirmed_tasks, demand, members
from agentcore.patterns.models import (
    CandidateEvidence,
    CandidateSource,
    GroupMember,
    ScriptGroup,
    SkillCandidate,
)
from agentcore.patterns.similarity import ALGORITHM, compare
from agentcore.registry.lifecycle import TRUSTED_PACKAGES, fixtures_enabled
from agentcore.registry.models import Skill, SkillActive, SkillPackage, SkillVersion
from agentcore.scripts.models import Script

CAPABILITIES = {
    "aggregate_table": ({"rows", "value_column", "operation"}, "groups"),
    "compare_columns": ({"left", "right", "keys", "left_value", "right_value"}, "comparisons"),
    "merge_tables": ({"left", "right", "left_keys", "right_keys"}, "rows"),
}


class RelatedTool(BaseModel):
    id: UUID
    tool_id: str
    version: str
    digest: str
    name: str
    relation: str
    reason: str


class Economics(BaseModel):
    observed_model_tokens: int | None = None
    tasks_with_telemetry: int | None = None
    creation_cost: str | None = None
    builder_tokens: int | None = None
    reviewer_tokens: int | None = None
    tester_tokens: int | None = None
    estimated_savings: str | None = None
    estimated_break_even: str | None = None
    estimated: bool | None = None
    basis: str | None = None


class Proposal(BaseModel):
    machine_name: str
    name: str
    category: str = "tables"
    purpose: str
    justification: str
    supported_tasks: list[str]
    parameters: list[str]
    proposed_output: str
    examples: list[str]
    task_count: int
    agent_count: int
    observed_window_days: int
    structural_features: list[str]
    generalization_reason: str
    limitations: list[str]
    conflicts: list[str]
    complexity: str
    required_permissions: list[str] | None = None
    potential_benefit: str
    proposal_kind: str
    related_tools: list[RelatedTool]
    economics: Economics


class CandidateView(BaseModel):
    id: UUID
    group_id: UUID
    status: str
    evidence_version: int
    evidence_digest: str
    source_ids: list[UUID]
    task_count: int
    proposal: Proposal | None


def _target(common: set[str], purpose: set[str]) -> str | None:
    if "join" in common:
        return "merge_tables"
    if "compare" in purpose and "absolute" in common:
        return "compare_columns"
    if "group" in common and common & {"sum", "count", "min", "max", "mean"}:
        return "aggregate_table"
    return None


def _related(
    db: Session,
    group: ScriptGroup,
    settings: Settings,
    current: list[Member],
    common: set[str],
    conflicts: list[str],
) -> list[RelatedTool]:
    target = _target(common, set.intersection(*(set(item.evidence.purpose) for item in current)))
    if target is None or not fixtures_enabled(settings):
        return []
    row = db.execute(
        select(Skill, SkillVersion, SkillPackage.digest)
        .join(SkillActive, SkillActive.skill_id == Skill.id)
        .join(SkillVersion, SkillVersion.id == SkillActive.version_id)
        .join(SkillPackage, SkillPackage.id == SkillVersion.package_id)
        .where(
            Skill.owner_id == group.owner_id,
            Skill.project_slug == group.project_slug,
            Skill.tool_id == target,
            Skill.enabled.is_(True),
            SkillVersion.status == "published",
            SkillVersion.origin == "trusted_fixture",
        )
    ).first()
    if row is None:
        return []
    skill, version, checksum = row
    if (skill.tool_id, version.version, checksum) not in TRUSTED_PACKAGES:
        return []
    manifest = version.manifest
    expected, output = CAPABILITIES[target]
    schema = manifest.get("input_schema", {})
    output_schema = manifest.get("output_schema", {})
    if not isinstance(schema, dict) or not isinstance(output_schema, dict):
        return []
    properties = schema.get("properties", {})
    outputs = output_schema.get("properties", {})
    if not isinstance(properties, dict) or not isinstance(outputs, dict):
        return []
    operations_match = True
    if target == "aggregate_table":
        operation = properties.get("operation", {})
        operations_match = isinstance(operation, dict) and bool(
            common & set(operation.get("enum", []))
        )
        operations_match = operations_match and "group_by" in properties
    if (
        not operations_match
        or not expected <= properties.keys()
        or output not in outputs
        or not manifest.get("purpose")
        or not manifest.get("limitations")
        or manifest.get("required_permissions") != []
    ):
        return []
    special = {"currency", "units", "rounding_mode", "rounding", "null_policy", "duplicates"}
    needs_review = bool(conflicts) or any(
        special.intersection(item.evidence.features.get("semantic", {})) for item in current
    )
    return [
        RelatedTool(
            id=skill.id,
            tool_id=skill.tool_id,
            version=version.version,
            digest=checksum,
            name=str(manifest.get("name", skill.tool_id)),
            relation="extension" if needs_review else "reuse",
            reason="rule_review" if needs_review else "operations_and_schema",
        )
    ]


def _economics(db: Session, group: ScriptGroup) -> Economics:
    if group.project_slug.startswith("synthetic-"):
        return Economics()
    keys = confirmed_tasks().where(GroupMember.group_id == group.id).subquery()
    observations = (
        select(
            ModelCall.agent_id, ModelCall.task_id, func.sum(ModelCall.total_tokens).label("tokens")
        )
        .join(keys, (keys.c.agent_id == ModelCall.agent_id) & (keys.c.task_id == ModelCall.task_id))
        .where(
            ModelCall.project_slug == group.project_slug,
            ModelCall.usage_status == "actual",
            ModelCall.total_tokens.is_not(None),
            ~ModelCall.provider.ilike("synthetic%"),
            ~ModelCall.usage_source.ilike("synthetic%"),
        )
        .group_by(ModelCall.agent_id, ModelCall.task_id)
    ).subquery()
    total, seen = db.execute(
        select(func.sum(observations.c.tokens), func.count()).select_from(observations)
    ).one()
    if total is None:
        return Economics()
    return Economics(
        observed_model_tokens=int(total),
        tasks_with_telemetry=seen,
        estimated=False,
        basis="confirmed_tasks_partial_model_calls",
    )


def _proposal(db: Session, group: ScriptGroup, settings: Settings, live: list[Member], tasks: int):
    common = set.intersection(*(set(item.evidence.features["operations"]) for item in live))
    conflicts = sorted(
        {key for a, b in combinations(live, 2) for key in compare(a.evidence, b.evidence).conflicts}
    )
    related = _related(db, group, settings, live, common, conflicts)
    proposal_kind = related[0].relation if related else "new"
    parameters = sorted({name for item in live for name in item.evidence.features["parameters"]})
    dates = [item.created_at.date() for item in live]
    labels = sorted(common)
    meaningful = labels[0] if labels else "python"
    return Proposal(
        machine_name=f"pattern_{meaningful}_{group.id.hex[:8]}",
        name="Повторяемая операция " + meaningful,
        purpose="Повторное использование проверенной схемы вычисления",
        justification=f"Наблюдались отдельные задачи: {tasks}",
        supported_tasks=labels,
        parameters=parameters,
        proposed_output="Структурированный результат по входной таблице",
        examples=["Синтетический пример: подайте небольшую таблицу с согласованными столбцами."],
        task_count=tasks,
        agent_count=len({item.agent_id for item in live}),
        observed_window_days=(max(dates) - min(dates)).days + 1,
        structural_features=labels,
        generalization_reason="Повторяются операции и структура; параметры требуют проверки.",
        limitations=[
            "Нет проверки результата обобщения",
            "Значения бизнес-параметров утверждает владелец",
        ],
        conflicts=conflicts,
        complexity="review"
        if conflicts or max(item.evidence.features["depth"] for item in live) > 18
        else "moderate",
        potential_benefit="reuse_observed_operation",
        proposal_kind=proposal_kind,
        related_tools=related,
        economics=_economics(db, group),
    )


def sync_candidates(
    db: Session, owner: UUID, project: str, min_tasks: int, settings: Settings
) -> None:
    groups = db.scalars(
        select(ScriptGroup)
        .where(
            ScriptGroup.owner_id == owner,
            ScriptGroup.project_slug == project,
        )
        .order_by(ScriptGroup.analyzed_at.desc(), ScriptGroup.id)
        .limit(96)
    ).all()
    for group in groups:
        live = members(db, owner, project, group=group.id)
        prior = db.scalar(select(SkillCandidate).where(SkillCandidate.group_id == group.id))
        tasks, _ = demand(db, group)
        if not live or tasks < min_tasks:
            if prior is not None and prior.status != "rejected":
                prior.status = "stale"
            continue
        proposal = _proposal(db, group, settings, live, tasks)
        keys = db.execute(confirmed_tasks().where(GroupMember.group_id == group.id)).all()
        identity = digest(
            [
                ALGORITHM,
                group.locked,
                sorted((str(item.id), item.evidence.sha256) for item in live),
                sorted((str(row.agent_id), str(row.task_id)) for row in keys),
                proposal.model_dump(mode="json", exclude={"economics"}),
            ]
        )
        if prior is not None and prior.evidence_digest == identity:
            continue
        if prior is not None and prior.rejected_digest == identity:
            prior.status = "rejected"
            continue
        status = {"reuse": "existing_tool", "extension": "extension"}.get(proposal.proposal_kind)
        status = status or (
            "review"
            if proposal.conflicts or group.locked or not proposal.supported_tasks
            else "ready"
        )
        if prior is None:
            prior = SkillCandidate(
                id=uuid4(),
                group_id=group.id,
                status=status,
                evidence_digest=identity,
                evidence_version=1,
            )
            db.add(prior)
        else:
            prior.evidence_version += 1
            prior.evidence_digest = identity
            prior.status = status
        db.flush()
        db.add(
            CandidateEvidence(
                candidate_id=prior.id,
                revision=prior.evidence_version,
                digest=identity,
                details=proposal.model_dump(mode="json"),
            )
        )
        db.flush()
        db.add_all(
            [
                CandidateSource(
                    candidate_id=prior.id, revision=prior.evidence_version, script_id=item.id
                )
                for item in live
            ]
        )


def candidate_query():
    return (
        select(SkillCandidate.id)
        .correlate(ScriptGroup)
        .where(
            SkillCandidate.group_id == ScriptGroup.id,
            SkillCandidate.status.not_in(("stale", "rejected")),
            ~select(CandidateSource.script_id)
            .join(Script, Script.id == CandidateSource.script_id)
            .where(
                CandidateSource.candidate_id == SkillCandidate.id,
                CandidateSource.revision == SkillCandidate.evidence_version,
                Script.expires_at <= func.now(),
            )
            .exists(),
        )
    )


def candidate_view(db: Session, group: ScriptGroup, settings: Settings) -> CandidateView | None:
    candidate = db.scalar(select(SkillCandidate).where(SkillCandidate.group_id == group.id))
    if candidate is None:
        return None
    script_ids = list(
        db.scalars(
            select(CandidateSource.script_id)
            .where(
                CandidateSource.candidate_id == candidate.id,
                CandidateSource.revision == candidate.evidence_version,
            )
            .order_by(CandidateSource.script_id)
        )
    )
    live = members(db, group.owner_id, group.project_slug, group=group.id)
    active = {item.id for item in live}
    tasks, _ = demand(db, group)
    status = candidate.status
    revision = db.get_one(CandidateEvidence, (candidate.id, candidate.evidence_version))
    details = revision.details
    valid = (
        bool(details)
        and set(script_ids) == active
        and (tasks >= settings.pattern_min_tasks and tasks >= details["task_count"])
    )
    if status != "rejected" and not valid:
        status = "stale"
    proposal = None
    if valid and status != "stale":
        proposal = Proposal.model_validate(details)
        if status != "rejected":
            proposal.economics = _economics(db, group)
            current = _related(
                db, group, settings, live, set(proposal.supported_tasks), proposal.conflicts
            )
            if current != proposal.related_tools:
                status = "stale"
                proposal = None
    return CandidateView(
        id=candidate.id,
        group_id=group.id,
        status=status,
        evidence_digest=candidate.evidence_digest,
        evidence_version=candidate.evidence_version,
        source_ids=[item for item in script_ids if item in active],
        task_count=tasks,
        proposal=proposal,
    )
