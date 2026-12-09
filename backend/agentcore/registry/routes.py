from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import Field
from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.orm import aliased

from agentcore.api.errors import ApiError
from agentcore.compute.models import ToolExecution
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.gateway.keys import authenticate_agent, require_scope
from agentcore.gateway.registry import PROJECT_PATTERN
from agentcore.gateway.routes import BEARER, AdminWrite
from agentcore.identity.sessions import authenticated
from agentcore.registry.lifecycle import (
    audit,
    checked_package,
    disable_tool,
    exact_version,
    fixtures_enabled,
    lock_owned_tool,
    mark_version,
    rollback_tool,
    synthetic_project,
)
from agentcore.registry.manifest import Manifest, StrictModel, check_version
from agentcore.registry.models import Skill, SkillActive, SkillPackage, SkillVersion
from agentcore.registry.packages import MAX_FILES, check_package, create_version
from agentcore.testing.gate import eligible_generated, generated_ids

router = APIRouter(prefix="/api/v1", tags=["registry"])
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(BEARER)]


@dataclass(frozen=True)
class RegistryAccess:
    owner_id: UUID | None
    project: str | None
    agent: bool
    source: bool
    fixtures: bool
    generated: tuple[UUID, ...] = ()


def registry_access(request: Request, db: DbSession, authorization: Bearer) -> RegistryAccess:
    enabled = fixtures_enabled(request.app.state.settings)
    if request.headers.get("authorization") is not None:
        identity = authenticate_agent(db, authorization.credentials if authorization else None)
        require_scope(identity, "tools:search")
        owner, project = identity.agent.owner_id, identity.agent.project_slug
        return RegistryAccess(
            owner,
            project,
            True,
            False,
            enabled,
            generated_ids(db, request.app.state.settings, owner, project),
        )
    user = authenticated(request, db).user
    return RegistryAccess(user.id, None, False, user.role_name in {"admin", "reviewer"}, enabled)


Access = Annotated[RegistryAccess, Depends(registry_access)]


def available_clause():
    return and_(
        Skill.enabled.is_(True),
        Skill.project_slug.like("synthetic-%"),
        SkillVersion.origin == "trusted_fixture",
        SkillVersion.status == "published",
        SkillVersion.id == SkillActive.version_id,
    )


def visible_query(access: RegistryAccess):
    observed_runs = (
        select(func.nullif(func.count(ToolExecution.id), 0))
        .where(
            ToolExecution.version_id == SkillVersion.id,
            ToolExecution.duration_ms.is_not(None),
        )
        .correlate(SkillVersion)
        .scalar_subquery()
    )
    query = (
        select(Skill, SkillVersion, SkillPackage.digest, SkillActive.version_id, observed_runs)
        .join(SkillVersion, SkillVersion.skill_id == Skill.id)
        .join(SkillPackage, SkillPackage.id == SkillVersion.package_id)
        .outerjoin(SkillActive, SkillActive.skill_id == Skill.id)
        .where(Skill.owner_id == access.owner_id)
    )
    if access.agent:
        if access.owner_id is None or access.project is None:
            return query.where(false())
        return query.where(
            Skill.project_slug == access.project,
            or_(
                available_clause() if access.fixtures else false(),
                and_(
                    SkillVersion.id.in_(access.generated), SkillVersion.id == SkillActive.version_id
                ),
            ),
        )
    return query


def tool_lookup(query, identifier: str, project: str | None = None):
    try:
        tool_uuid = UUID(identifier)
    except ValueError:
        query = query.where(Skill.tool_id == identifier)
    else:
        query = query.where(Skill.id == tool_uuid)
    if project is not None:
        query = query.where(Skill.project_slug == project)
    return query


def current_query(query):
    version = aliased(SkillVersion)
    newest = (
        select(version.id)
        .where(version.skill_id == Skill.id)
        .order_by(version.created_at.desc(), version.id)
        .limit(1)
        .correlate(Skill)
        .scalar_subquery()
    )
    return query.where(SkillVersion.id == func.coalesce(SkillActive.version_id, newest))


def resolve(
    scope: RegistryAccess,
    db: DbSession,
    identifier: str,
    version: str | None = None,
    project: str | None = None,
):
    query = tool_lookup(visible_query(scope), identifier, project)
    if version is None:
        query = current_query(query)
    else:
        try:
            check_version(version)
        except ValueError:
            raise ApiError(422, "invalid_version", "Version must be valid SemVer.") from None
        query = query.where(SkillVersion.version == version)
    matches = db.execute(query.limit(2)).all()
    if not matches:
        raise ApiError(404, "tool_not_found", "Tool or version was not found.")
    if len(matches) > 1:
        raise ApiError(409, "ambiguous_tool", "Choose a project or use the catalog UUID.")
    return matches[0]


class ToolSummary(StrictModel):
    id: UUID
    tool_id: str
    name: str
    description: str
    category: str
    project_slug: str
    version: str
    status: str
    enabled: bool
    available: bool
    created_at: datetime
    digest: str
    test_result: str | None = None
    call_count: int | None = None


class ToolDetail(ToolSummary):
    manifest: Manifest


class ToolPage(StrictModel):
    items: list[ToolSummary]
    total: int


class DraftInput(StrictModel):
    project: str = Field(pattern=PROJECT_PATTERN.pattern, max_length=64)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    files: dict[str, str] = Field(max_length=MAX_FILES)


class RollbackInput(StrictModel):
    version: str = Field(min_length=1, max_length=64)


def summarize(row, access: RegistryAccess) -> ToolSummary:
    skill, version, digest, active_id, call_count = row
    doc = version.manifest
    available = (version.id in access.generated and version.id == active_id) or (
        access.fixtures
        and skill.enabled
        and synthetic_project(skill.project_slug)
        and version.origin == "trusted_fixture"
        and version.status == "published"
        and version.id == active_id
    )
    return ToolSummary(
        id=skill.id,
        tool_id=skill.tool_id,
        name=doc["name"],
        description=doc["description"],
        category=doc["category"],
        project_slug=skill.project_slug,
        version=version.version,
        status=version.status,
        enabled=skill.enabled,
        available=available,
        created_at=version.created_at,
        digest=digest,
        call_count=call_count,
    )


def detail(row, access: RegistryAccess) -> ToolDetail:
    return ToolDetail(
        **summarize(row, access).model_dump(), manifest=Manifest.model_validate(row[1].manifest)
    )


@router.get("/tools")
def catalog(
    access: Access,
    db: DbSession,
    response: Response,
    q: Annotated[str, Query(max_length=160)] = "",
    category: Annotated[str | None, Query(max_length=64)] = None,
    project: Annotated[str | None, Query(max_length=64)] = None,
    status: Literal["draft", "published", "deprecated", "revoked", "disabled"] | None = None,
    sort: Literal["newest", "oldest", "name"] = "newest",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> ToolPage:
    response.headers["Cache-Control"] = "no-store"
    name = SkillVersion.manifest["name"].astext
    query = current_query(visible_query(access))
    if q.strip():
        query = query.where(
            or_(
                name.icontains(q.strip(), autoescape=True),
                Skill.tool_id.icontains(q.strip(), autoescape=True),
                SkillVersion.manifest["description"].astext.icontains(q.strip(), autoescape=True),
                SkillVersion.manifest["purpose"].astext.icontains(q.strip(), autoescape=True),
            )
        )
    if category is not None:
        query = query.where(SkillVersion.manifest["category"].astext == category)
    if project is not None:
        query = query.where(Skill.project_slug == project)
    if status == "disabled":
        query = query.where(Skill.enabled.is_(False))
    elif status is not None:
        query = query.where(SkillVersion.status == status, Skill.enabled.is_(True))
    order = {
        "newest": SkillVersion.created_at.desc(),
        "oldest": SkillVersion.created_at,
        "name": func.lower(name),
    }[sort]
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return ToolPage(
        total=total,
        items=[
            summarize(row, access)
            for row in db.execute(query.order_by(order, Skill.id).limit(limit).offset(offset))
        ],
    )


@router.get("/tools/{tool_id}")
def get_tool(tool_id: str, access: Access, db: DbSession, response: Response) -> ToolDetail:
    response.headers["Cache-Control"] = "no-store"
    return detail(resolve(access, db, tool_id), access)


@router.get("/tools/{tool_id}/versions")
def versions(
    tool_id: str,
    access: Access,
    db: DbSession,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> ToolPage:
    response.headers["Cache-Control"] = "no-store"
    skill = resolve(access, db, tool_id)[0]
    query = visible_query(access).where(Skill.id == skill.id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(SkillVersion.created_at.desc(), SkillVersion.id).limit(limit).offset(offset)
    )
    return ToolPage(items=[summarize(row, access) for row in rows], total=total)


@router.get("/tools/{tool_id}/versions/{version}")
def get_version(
    tool_id: str, version: str, access: Access, db: DbSession, response: Response
) -> ToolDetail:
    response.headers["Cache-Control"] = "no-store"
    return detail(resolve(access, db, tool_id, version), access)


class Document(StrictModel):
    text: str


class TestFiles(StrictModel):
    files: list[str]
    result: str | None = None


@router.get("/tools/{tool_id}/versions/{version}/documentation")
def documentation(
    tool_id: str, version: str, access: Access, db: DbSession, response: Response
) -> Document:
    response.headers["Cache-Control"] = "no-store"
    return Document(
        text=checked_package(db, resolve(access, db, tool_id, version)[1]).files["README.md"]
    )


@router.get("/tools/{tool_id}/versions/{version}/source")
def source(
    tool_id: str, version: str, access: Access, db: DbSession, response: Response
) -> Document:
    response.headers["Cache-Control"] = "no-store"
    resolved = resolve(access, db, tool_id, version)
    if not access.source:
        raise ApiError(
            403, "tool_source_forbidden", "Source requires reviewer or administrator access."
        )
    return Document(text=checked_package(db, resolved[1]).files["main.py"])


@router.get("/tools/{tool_id}/versions/{version}/tests")
def tests(
    tool_id: str, version: str, access: Access, db: DbSession, response: Response
) -> TestFiles:
    response.headers["Cache-Control"] = "no-store"
    package = checked_package(db, resolve(access, db, tool_id, version)[1])
    return TestFiles(files=sorted(name for name in package.files if name.startswith("tests/")))


@router.post("/admin/tools/drafts", status_code=201)
def draft(
    body: DraftInput, admin: AdminWrite, db: DbSession, request: Request, response: Response
) -> ToolDetail:
    settings: Settings = request.app.state.settings
    if not fixtures_enabled(settings) or not synthetic_project(body.project):
        raise ApiError(403, "registry_scope_forbidden", "Use an enabled synthetic workspace.")
    package = check_package(body.files, body.digest)
    skill, version = create_version(db, admin.user.id, body.project, package)
    audit(db, admin.user.id, "draft_created", skill, version)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    scope = RegistryAccess(admin.user.id, None, False, True, True)
    return detail((skill, version, package.digest, None, None), scope)


@router.post("/admin/tools/{tool_id}/disable", status_code=204)
def disable(tool_id: UUID, admin: AdminWrite, db: DbSession) -> None:
    disable_tool(db, lock_owned_tool(db, admin.user.id, tool_id))
    db.commit()


@router.post("/admin/tools/{tool_id}/rollback", status_code=204)
def rollback(
    tool_id: UUID, body: RollbackInput, admin: AdminWrite, db: DbSession, request: Request
) -> None:
    skill = lock_owned_tool(db, admin.user.id, tool_id)
    target = exact_version(db, skill, body.version)
    if target.origin != "trusted_fixture" and not eligible_generated(
        db, request.app.state.settings, skill, target
    ):
        raise ApiError(
            409, "rollback_not_allowed", "The previous version has no active runtime admission."
        )
    rollback_tool(db, skill, target)
    db.commit()


@router.post("/admin/tools/{tool_id}/versions/{version}/deprecate", status_code=204)
def deprecate(tool_id: UUID, version: str, admin: AdminWrite, db: DbSession) -> None:
    skill = lock_owned_tool(db, admin.user.id, tool_id)
    mark_version(db, skill, exact_version(db, skill, version), "deprecated")
    db.commit()


@router.post("/admin/tools/{tool_id}/versions/{version}/revoke", status_code=204)
def revoke(tool_id: UUID, version: str, admin: AdminWrite, db: DbSession) -> None:
    skill = lock_owned_tool(db, admin.user.id, tool_id)
    mark_version(db, skill, exact_version(db, skill, version), "revoked")
    db.commit()
