from pydantic import JsonValue, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.approvals.handoff import ApprovedBuildInput
from agentcore.approvals.models import PublicationReview
from agentcore.builder.models import BuildArtifact
from agentcore.pipeline.models import TesterRequest
from agentcore.registry.models import SkillVersion
from agentcore.testing.harness import CaseResult
from agentcore.testing.models import OracleEvidence, SuiteRecord
from agentcore.testing.specification import TestCase, TestSuite, content_digest
from agentcore.testing.storage import load_suite, oracle_subject, oracle_valid
from agentcore.testing.tester import reviewed_manifest, validate_case


def include_regressions(
    db: Session, request: TesterRequest, accepted: ApprovedBuildInput, proposed: TestSuite
) -> TestSuite:
    current = db.get_one(BuildArtifact, request.artifact_id)
    version = db.get_one(SkillVersion, current.version_id)
    candidates = (
        select(SuiteRecord)
        .join(TesterRequest, TesterRequest.id == SuiteRecord.request_id)
        .join(BuildArtifact, BuildArtifact.id == TesterRequest.artifact_id)
        .join(SkillVersion, SkillVersion.id == BuildArtifact.version_id)
        .where(
            SkillVersion.skill_id == version.skill_id,
            BuildArtifact.id != current.id,
            BuildArtifact.created_at <= current.created_at,
        )
        .order_by(
            BuildArtifact.created_at.desc(), BuildArtifact.id.desc(), SuiteRecord.version.desc()
        )
        .limit(1)
    )
    latest = db.scalar(candidates.where(TesterRequest.pipeline_id == request.pipeline_id))
    published = db.scalar(
        candidates.join(PublicationReview, PublicationReview.version_id == SkillVersion.id).where(
            PublicationReview.status == "published"
        )
    )
    prior = list({row.id: row for row in (latest, published) if row is not None}.values())
    if not prior:
        return proposed
    manifest = reviewed_manifest(db, accepted, request)
    additions: dict[str, TestCase] = {}
    try:
        for record in prior:
            previous = load_suite(db, record)
            for case in previous.cases:
                if not case.mandatory or case.source == "builder":
                    continue
                identity = (
                    "regression-"
                    + content_digest(
                        {
                            "input": case.input,
                            "assertion": case.assertion.model_dump(mode="json"),
                            "category": case.category,
                            "timeout_ms": case.timeout_ms,
                            "visibility": case.visibility,
                        }
                    )[:24]
                )
                if identity in additions:
                    continue
                retained = TestCase.model_validate(
                    {
                        **case.model_dump(mode="json"),
                        "source": "regression",
                        "test_id": identity,
                        "suite_id": proposed.suite_id,
                        "tool_version": proposed.tool_version,
                        "package_digest": proposed.package_digest,
                        "predecessor": previous.digest,
                        "oracle_status": "unverified",
                        "oracle_evidence": None,
                    }
                )
                validate_case(retained, manifest)
                if (
                    previous.requirements_revision == proposed.requirements_revision
                    and previous.evidence_digest == proposed.evidence_digest
                    and oracle_valid(db, record, case)
                ):
                    evidence = db.get_one(OracleEvidence, case.oracle_evidence)
                    details: dict[str, JsonValue] = {
                        "subject": oracle_subject(retained),
                        "actor_id": str(evidence.actor_id),
                        "method": "regression_reuse",
                        "previous_evidence": evidence.digest,
                    }
                    digest = content_digest(details)
                    entry = db.get(OracleEvidence, digest)
                    if entry is None:
                        db.add(
                            OracleEvidence(
                                digest=digest,
                                actor_id=evidence.actor_id,
                                request_id=request.id,
                                details=details,
                            )
                        )
                    retained = TestCase.model_validate(
                        {
                            **retained.model_dump(mode="json"),
                            "oracle_status": "verified",
                            "oracle_evidence": digest,
                        }
                    )
                additions[identity] = retained
        return TestSuite.model_validate(
            {
                **proposed.model_dump(mode="json"),
                "cases": [
                    case.model_dump(mode="json") for case in [*proposed.cases, *additions.values()]
                ],
            }
        )
    except (ValidationError, ValueError):
        raise ApiError(
            409,
            "regression_contract_conflict",
            "Mandatory regression cases require reconsideration.",
        ) from None


def revision_feedback(suite: TestSuite, results: list[CaseResult]) -> list[dict[str, JsonValue]]:
    by_id = {result.test_id: result for result in results}
    feedback: list[dict[str, JsonValue]] = []
    for case in suite.cases:
        result = by_id.get(case.test_id)
        if not case.mandatory or case.oracle_status != "verified" or result is None:
            continue
        if (
            result.status != "failed"
            or not result.executed
            or result.error not in {"output_mismatch", "domain_error"}
        ):
            continue
        item: dict[str, JsonValue] = {"code": result.error, "category": case.category}
        if case.visibility == "diagnostic":
            item["test_id"] = case.test_id
            item["assertion"] = case.assertion.model_dump(mode="json")
            item["actual"] = result.actual
        feedback.append(item)
    return feedback[:8]
