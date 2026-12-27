"""Registry projections. A requested audience never confers publication rights."""

from typing import Literal
from uuid import UUID

from connector.common.skill_tree import checksums
from fastapi import Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select

from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent
from agentcore.gateway.keys import require_scope
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import AdminWrite, AgentAuth
from agentcore.identity.sessions import Authenticated
from agentcore.registry.models import Skill, SkillPackage, SkillVersion
from agentcore.registry.native import NativeSubmission as Entry
from agentcore.registry.native_review import verified_files
from agentcore.testing.gate import eligible_generated

from .exchange_routes import router

Audience = Literal["private", "project", "organization"]


def available(db: DbSession, request: Request, item: Entry, author: Agent) -> bool:
    if item.status != "published" or not item.version_id or author.status != "active":
        return False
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


def visible(agent: Agent):
    # No cross-owner grants without an organizational membership model.
    return and_(
        Agent.owner_id == agent.owner_id,
        or_(
            Agent.id == agent.id,
            and_(
                Agent.project_slug == agent.project_slug,
                Entry.audience.in_(["project", "organization"]),
            ),
        ),
    )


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
        items.append(
            dict(
                id=item.id,
                slug=item.slug,
                category=item.category,
                author=agent.owner_id,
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
    if item.status == "published":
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
