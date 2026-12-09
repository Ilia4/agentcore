from time import perf_counter
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import Field, JsonValue
from sqlalchemy import and_, case, func, select

from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.gateway.keys import require_scope
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import AgentAuth
from agentcore.registry.lifecycle import fixtures_enabled
from agentcore.registry.manifest import Manifest, Permission, StrictModel
from agentcore.registry.models import Skill, SkillPackage, SkillVersion
from agentcore.registry.routes import RegistryAccess, visible_query
from agentcore.testing.gate import generated_ids

router = APIRouter(prefix="/api/v1/tools", tags=["registry"])
Category = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")]


class SearchInput(StrictModel):
    query: str = Field(min_length=1, max_length=240)
    categories: list[Category] = Field(default_factory=list, max_length=8)
    top_k: int = Field(default=5, ge=1, le=10)


class SearchHit(StrictModel):
    id: UUID
    tool_id: str
    version: str
    name: str
    description: str
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue]
    limitations: list[str]
    contraindications: list[str]
    null_policy: str
    required_permissions: list[Permission]
    example: dict[str, JsonValue]
    package_digest: str
    score: float


class SearchResults(StrictModel):
    items: list[SearchHit]
    duration_ms: float
    result_count: int


@router.post("/search")
def search(
    body: SearchInput, principal: AgentAuth, db: DbSession, request: Request, response: Response
) -> SearchResults:
    require_scope(principal, "tools:search")
    rate_limit(db, subject=str(principal.agent.id), action="tools_search", maximum=60)
    start = perf_counter()
    response.headers["Cache-Control"] = "no-store"
    settings: Settings = request.app.state.settings
    scope = RegistryAccess(
        principal.agent.owner_id,
        principal.agent.project_slug,
        True,
        False,
        fixtures_enabled(settings),
        generated_ids(db, settings, principal.agent.owner_id, principal.agent.project_slug),
    )
    if (
        not body.query.strip()
        or not (scope.fixtures or scope.generated)
        or scope.owner_id is None
        or scope.project is None
    ):
        return SearchResults(
            items=[], duration_ms=round((perf_counter() - start) * 1000, 3), result_count=0
        )
    # Index and query use the same alphabet normalization and dictionaries.
    latin = func.regexp_replace(body.query, "[^A-Za-z0-9]+", " ", "g")
    cyrillic = func.regexp_replace(body.query.lower().replace("ё", "е"), "[^а-я0-9]+", " ", "g")
    english = func.plainto_tsquery("pg_catalog.english", latin)
    russian = func.plainto_tsquery("pg_catalog.russian", cyrillic)
    terms = case(
        (and_(func.numnode(english) > 0, func.numnode(russian) > 0), english.op("&&")(russian)),
        else_=english.op("||")(russian),
    )
    query = visible_query(scope).where(SkillVersion.search_vector.op("@@")(terms))
    if body.categories:
        query = query.where(SkillVersion.manifest["category"].astext.in_(body.categories))
    eligible = (
        query.with_only_columns(
            Skill.id,
            Skill.tool_id,
            SkillVersion.version,
            SkillVersion.manifest,
            SkillPackage.digest,
            SkillVersion.search_vector,
        )
        .cte("eligible_tools")
        .prefix_with("MATERIALIZED")
    )
    rank = func.ts_rank_cd(eligible.c.search_vector, terms, 32).label("relevance")
    rows = db.execute(
        select(
            eligible.c.id,
            eligible.c.tool_id,
            eligible.c.version,
            eligible.c.manifest,
            eligible.c.digest,
            rank,
        )
        .order_by(rank.desc(), eligible.c.tool_id, eligible.c.id)
        .limit(body.top_k)
    )
    hits = []
    for identity, tool_id, version, manifest, digest, score in rows:
        doc = Manifest.model_validate(manifest)
        hits.append(
            SearchHit(
                id=identity,
                tool_id=tool_id,
                version=version,
                name=doc.name,
                description=doc.description,
                input_schema=doc.input_schema,
                output_schema=doc.output_schema,
                limitations=doc.limitations,
                contraindications=doc.contraindications,
                null_policy=doc.null_policy,
                required_permissions=doc.required_permissions,
                example=doc.examples[0].model_dump(mode="json"),
                package_digest=digest,
                score=float(score),
            )
        )
    return SearchResults(
        items=hits, duration_ms=round((perf_counter() - start) * 1000, 3), result_count=len(hits)
    )
