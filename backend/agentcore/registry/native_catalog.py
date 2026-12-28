"""Registry projections. A requested audience never confers publication rights."""

from typing import Literal
from uuid import UUID

from connector.common.skill_tree import checksums
from fastapi import Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from agentcore.ai.bridge_provider import permit
from agentcore.analytics.aggregation import known_total
from agentcore.analytics.usage import usage_records
from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent
from agentcore.gateway.keys import require_scope
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import AdminWrite, AgentAuth
from agentcore.gateway.usage_models import ModelCall
from agentcore.identity.accounts import require_owner
from agentcore.identity.models import User
from agentcore.identity.sessions import Authenticated
from agentcore.registry.models import Skill, SkillPackage, SkillVersion
from agentcore.registry.native import LibraryGrant, NativeFeedback, NativeReport
from agentcore.registry.native import NativeSubmission as Entry
from agentcore.registry.native_review import verified_files
from agentcore.testing.gate import eligible_generated, native_admission

from .exchange_routes import router

Audience = Literal["private", "project", "organization"]


def available(db: DbSession, request: Request, item: Entry, author: Agent) -> bool:
    if item.status != "published" or author.status != "active":
        return False
    if not item.version_id:
        report = db.scalar(
            select(NativeReport).where(
                NativeReport.submission_id == item.id, NativeReport.approved_by.is_not(None)
            )
        )
        if not report or report.approved_by != author.owner_id:
            return False
        try:
            permit(request.app.state.settings, author.project_slug or "")
        except ApiError:
            return False
        return native_admission(db, item, author, report)
    version = db.get(SkillVersion, item.version_id)
    skill = db.get(Skill, version.skill_id) if version else None
    if not (
        skill
        and version
        and skill.owner_id == author.owner_id
        and skill.project_slug == author.project_slug
        and version.package_id == item.package_id
    ):
        return False
    verified_files(db.get_one(SkillPackage, item.package_id), item)
    return eligible_generated(db, request.app.state.settings, skill, version)


def shared(owner, project):
    """Both the issuing and the consuming account need a matching live grant."""
    publisher = aliased(LibraryGrant)
    consumer = aliased(LibraryGrant)
    return (
        select(1)
        .select_from(publisher)
        .join(consumer, consumer.organization == publisher.organization)
        .join(User, User.id == consumer.user_id)
        .where(
            publisher.user_id == Agent.owner_id,
            consumer.user_id == owner,
            User.is_active,
            User.status == "active",
            or_(
                and_(
                    Entry.audience == "organization",
                    publisher.project == "*",
                    consumer.project == "*",
                ),
                and_(
                    Entry.audience == "project",
                    publisher.project == Agent.project_slug,
                    consumer.project == Agent.project_slug,
                    consumer.project == project,
                ),
            ),
        )
        .correlate(Agent, Entry)
        .exists()
    )


def visible(agent: Agent):
    return or_(
        Agent.id == agent.id,
        and_(
            Agent.owner_id == agent.owner_id,
            Agent.project_slug == agent.project_slug,
            Entry.audience.in_(["project", "organization"]),
        ),
        and_(
            Entry.status == "published",
            shared(agent.owner_id, agent.project_slug),
            Agent.project_slug.startswith("synthetic-")
            == bool((agent.project_slug or "").startswith("synthetic-")),
        ),
    )


class GrantInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    organization: str = Field(max_length=64, pattern="^[a-z][a-z0-9-]*$")
    project: str = Field(max_length=64, pattern=r"^(?:[*]|[a-z][a-z0-9-]*)$")
    enabled: bool = Field(strict=True)


@router.get("/memberships")
def grants(user: Authenticated, db: DbSession) -> list[dict]:
    require_owner(user)
    return [
        dict(user_id=row.user_id, organization=row.organization, project=row.project)
        for row in db.scalars(
            select(LibraryGrant).order_by(
                LibraryGrant.organization, LibraryGrant.project, LibraryGrant.user_id
            )
        )
    ]


@router.post("/memberships")
def manage_grant(body: GrantInput, admin: AdminWrite, db: DbSession) -> dict:
    require_owner(admin)
    member = db.get(User, body.user_id, with_for_update=True)
    if not member or (body.enabled and not member.can_sign_in):
        raise ApiError(404, "member_missing", "Active account required.")
    previous = db.get(LibraryGrant, (body.user_id, body.organization, body.project))
    if not body.enabled and previous:
        db.delete(previous)
    if body.enabled and not previous:
        db.add(
            LibraryGrant(
                user_id=member.id,
                organization=body.organization,
                project=body.project,
                granted_by=admin.user.id,
            )
        )
    db.commit()
    return {"enabled": body.enabled}


def library(db: DbSession, request: Request, scope, q: str, *, published: bool) -> list[dict]:
    query = (
        select(Entry, Agent, SkillPackage)
        .join(Agent, Agent.id == Entry.agent_id)
        .join(SkillPackage, SkillPackage.id == Entry.package_id)
        .where(scope)
    )
    if published:
        query = query.where(Entry.status == "published")
    if q.strip():
        document = func.concat_ws(
            " ",
            Entry.category,
            Entry.slug,
            Entry.analysis["purpose"].astext,
            SkillPackage.files["SKILL.md"].astext,
        )
        query = query.where(
            or_(
                *(
                    func.to_tsvector("pg_catalog." + lang, document).op("@@")(
                        func.plainto_tsquery("pg_catalog." + lang, q)
                    )
                    for lang in ("english", "russian")
                )
            )
        )
    items = []
    for item, agent, package in db.execute(
        query.order_by(Entry.created_at.desc(), Entry.id).limit(100)
    ):
        ready = available(db, request, item, agent)
        if published and not ready:
            continue
        if published:
            items.append(
                dict(
                    id=item.id,
                    slug=item.slug,
                    category=item.category,
                    description=package.files["SKILL.md"][:250],
                    revision=item.revision,
                    digest=item.digest,
                    platform=item.platform,
                    runtime_version=item.runtime_version,
                    installable=True,
                )
            )
            continue
        owner = db.get(User, agent.owner_id) if agent.owner_id else None
        report = db.scalar(
            select(NativeReport)
            .where(NativeReport.submission_id == item.id)
            .order_by(NativeReport.created_at.desc())
            .limit(1)
        )
        items.append(
            dict(
                id=item.id,
                slug=item.slug,
                category=item.category,
                author=agent.owner_id,
                author_label=owner.display_name or owner.username if owner else None,
                project=agent.project_slug,
                report=report.evidence if report else None,
                document=package.files.get("SKILL.md")
                if report and item.status == "awaiting_approval"
                else None,
                agent=agent.name,
                agent_id=agent.id,
                created_at=item.created_at,
                revision=item.revision,
                digest=item.digest,
                status=item.status,
                audience=item.audience,
                platform=item.platform,
                runtime_version=item.runtime_version,
                files=sorted(package.files),
                description=package.files["SKILL.md"].strip()[:300],
                analysis=item.analysis,
                parent_id=item.parent_id,
                builder_agent=item.builder_agent,
                report_id=report.id if report else None,
                installable=ready,
            )
        )
    return items


@router.get("/library")
def list_library(
    user: Authenticated, db: DbSession, request: Request, q: str = Query("", max_length=120)
) -> list[dict]:
    return library(db, request, Agent.owner_id == user.user.id, q, published=False)


@router.post("/search")
def find_skills(
    actor: AgentAuth, db: DbSession, request: Request, q: str = Query("", max_length=120)
) -> dict:
    require_scope(actor, "tools:search")
    return {"items": library(db, request, visible(actor.agent), q, published=True)}


@router.post("/submissions/{identity}/audience")
def change_audience(identity: UUID, audience: Audience, admin: AdminWrite, db: DbSession) -> dict:
    item = db.scalar(
        select(Entry)
        .join(Agent)
        .where(Entry.id == identity, Agent.owner_id == admin.user.id)
        .with_for_update()
    )
    if not item:
        raise ApiError(404, "skill_missing", "Submission unavailable.")
    if item.status not in {"quarantined", "awaiting_review"}:
        raise ApiError(409, "review_required", "Change audience on a new revision.")
    item.audience = audience
    db.commit()
    return {"audience": audience}


class NativeDownload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    digest: str = Field(pattern="^[0-9a-f]{64}$")


class NativeBundle(NativeDownload):
    files: dict[str, str]
    checksums: dict[str, str]


@router.post("/download")
def download_skill(
    body: NativeDownload, actor: AgentAuth, db: DbSession, request: Request, response: Response
) -> NativeBundle:
    require_scope(actor, "tools:search")
    rate_limit(db, subject=str(actor.agent.id), action="native-download", maximum=20)
    row = db.execute(
        select(Entry, Agent)
        .join(Agent)
        .where(Entry.id == body.id, Entry.digest == body.digest, visible(actor.agent))
        .with_for_update()
    ).first()
    if not row or not available(db, request, *row):
        raise ApiError(404, "skill_unavailable", "No approved skill available.")
    item, author = row
    if (
        item.platform != "hermes"
        or actor.agent.runtime != "hermes"
        or not actor.agent.runtime_version
        or item.runtime_version != actor.agent.runtime_version
    ):
        raise ApiError(409, "unsupported_runtime", "Runtime compatibility is unverified.")
    files = verified_files(db.get_one(SkillPackage, item.package_id), item)
    if set(files) != {"SKILL.md"}:
        raise ApiError(409, "unsupported_files", "Only approved documentation can be installed.")
    response.headers["Cache-Control"] = "no-store"
    return NativeBundle(
        id=item.id,
        digest=item.digest,
        files=files,
        checksums=checksums({k: v.encode() for k, v in files.items()}),
    )


class Feedback(NativeDownload):
    event_id: UUID
    outcome: Literal["created", "installed", "success", "failure", "suggestion"]
    suggestion: Literal["examples", "simplify", "documentation", "generalize", "unsafe"] | None = (
        None
    )
    duration_ms: int | None = Field(default=None, ge=0, le=86400000, strict=True)
    call_id: UUID | None = None


@router.post("/feedback")
def feedback(body: Feedback, actor: AgentAuth, db: DbSession, request: Request) -> dict:
    require_scope(actor, "events:write")
    rate_limit(db, subject=str(actor.agent.id), action="native-feedback", maximum=60)
    agent = actor.agent
    item = db.scalar(
        select(Entry)
        .join(Agent)
        .where(Entry.id == body.id, Entry.digest == body.digest, visible(agent))
        .with_for_update()
    )
    if (
        not item
        or (body.outcome == "created" and item.agent_id != agent.id)
        or (
            body.outcome != "created"
            and not available(db, request, item, db.get_one(Agent, item.agent_id))
        )
    ):
        raise ApiError(404, "skill_unavailable", "Version unavailable.")
    data = body.model_dump(exclude={"id", "digest"})
    previous = db.get(NativeFeedback, (agent.id, body.event_id))
    if previous:
        if previous.submission_id != item.id or any(
            getattr(previous, k) != v for k, v in data.items()
        ):
            raise ApiError(409, "feedback_conflict", "Conflicting delivery.")
        return {"recorded": True}
    if body.call_id:
        call = db.get(ModelCall, body.call_id)
        if (
            not call
            or call.agent_id != agent.id
            or call.project_slug != agent.project_slug
            or body.outcome not in {"created", "success", "failure"}
        ):
            raise ApiError(422, "invalid_model_call", "Attribution unavailable.")
    if body.outcome == "suggestion" and not body.suggestion:
        raise ApiError(422, "suggestion_missing", "Select an improvement.")
    db.add(NativeFeedback(agent_id=agent.id, submission_id=item.id, **data))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "feedback_conflict", "Duplicate attribution.") from None
    return {"recorded": True}


@router.post("/submissions/{identity}/revoke")
def revoke(identity: UUID, admin: AdminWrite, db: DbSession) -> dict:
    allowed = Agent.owner_id == admin.user.id
    if admin.user.is_platform_owner:
        allowed = or_(allowed, and_(Entry.status == "published", Entry.audience != "private"))
    item = db.scalar(
        select(Entry).join(Agent).where(Entry.id == identity, allowed).with_for_update()
    )
    if not item:
        raise ApiError(404, "skill_missing", "Submission unavailable.")
    item.status = "revoked"
    db.commit()
    return {"status": "revoked"}


@router.get("/submissions/{identity}/history")
def history(identity: UUID, user: Authenticated, db: DbSession) -> list[dict]:
    item = db.scalar(
        select(Entry).join(Agent).where(Entry.id == identity, Agent.owner_id == user.user.id)
    )
    if not item:
        raise ApiError(404, "skill_missing", "Submission unavailable.")
    rows = db.execute(
        select(Entry, SkillPackage)
        .join(SkillPackage)
        .where(
            Entry.agent_id == item.agent_id,
            Entry.category == item.category,
            Entry.slug == item.slug,
        )
        .order_by(Entry.revision)
    )
    result = []
    previous: dict[str, str] = {}
    for revision, package in rows:
        current = checksums({k: v.encode() for k, v in package.files.items()})
        result.append(
            dict(
                id=revision.id,
                revision=revision.revision,
                status=revision.status,
                digest=revision.digest,
                added=sorted(current.keys() - previous.keys()),
                removed=sorted(previous.keys() - current.keys()),
                modified=sorted(
                    k for k in current.keys() & previous.keys() if previous[k] != current[k]
                ),
            )
        )
        previous = current
    return result


@router.get("/analytics")
def native_metrics(user: Authenticated, db: DbSession, synthetic: bool = False) -> list[dict]:
    """Only operator-authorized measurements attributed once to this version."""
    normalized = usage_records(user.user.id)
    receipt = normalized.c
    total, _ = known_total(receipt)
    event = NativeFeedback
    created = event.outcome == "created"
    used = event.outcome.in_(["success", "failure"])
    synthetic_filter = Agent.project_slug.startswith("synthetic-")
    query = (
        select(
            Entry.id,
            Entry.agent_id,
            Entry.slug,
            Entry.revision,
            Agent.name,
            func.count().filter(event.outcome == "installed").label("installs"),
            func.count().filter(used).label("uses"),
            func.count().filter(event.outcome == "failure").label("failures"),
            func.count()
            .filter(and_(event.outcome == "success", event.agent_id != Entry.agent_id))
            .label("reuse"),
            func.count(func.distinct(event.agent_id)).filter(used).label("agents"),
            func.sum(total).filter(created).label("creation_tokens"),
            func.sum(total).filter(used).label("use_tokens"),
            func.count(total).filter(used).label("measured_uses"),
            func.avg(event.duration_ms).filter(used).label("mean_ms"),
            func.count().filter(event.outcome == "suggestion").label("suggestions"),
            func.max(event.created_at).filter(used).label("last_use"),
            func.count().over(partition_by=Entry.agent_id).label("submitted_revisions"),
        )
        .join(Agent, Agent.id == Entry.agent_id)
        .outerjoin(event, event.submission_id == Entry.id)
        .outerjoin(
            ModelCall,
            and_(
                ModelCall.id == event.call_id,
                ModelCall.agent_id == event.agent_id,
                ModelCall.project_slug == Agent.project_slug,
            ),
        )
        .outerjoin(
            normalized,
            and_(
                receipt.record_id == ModelCall.id,
                receipt.grain == "model_call",
                receipt.overlap.is_(None),
                receipt.provenance.in_(["observed", "synthetic"]),
            ),
        )
        .where(Agent.owner_id == user.user.id, synthetic_filter if synthetic else ~synthetic_filter)
        .group_by(Entry.id, Agent.id)
        .order_by(func.count().filter(used).desc(), Entry.created_at.desc())
        .limit(100)
    )
    results = []
    for row in db.execute(query).mappings():
        metrics = dict(row)
        if metrics["measured_uses"] != metrics["uses"]:
            metrics["use_tokens"] = None
        results.append(
            {
                **metrics,
                "synthetic": synthetic,
                "prevented_builds": None,
                "measured_savings": None,
                "forecast": None,
                "roi": None,
            }
        )
    return results
