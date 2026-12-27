from typing import Literal
from uuid import UUID

from connector.common.http import ConnectorError
from connector.common.native_package import package_files
from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from agentcore.api.errors import ApiError
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent
from agentcore.gateway.keys import require_scope
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.routes import AgentAuth
from agentcore.registry.models import SkillPackage
from agentcore.registry.native import NativeSubmission

from .native_security import screening

router = APIRouter(prefix="/api/v1/exchange", tags=["skill exchange"])


class NativeUpload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    format: Literal[1]
    category: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")
    slug: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    checksums: dict[str, str] = Field(min_length=1, max_length=32)
    files: dict[str, str] = Field(min_length=1, max_length=32)


class NativeReceipt(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    digest: str
    revision: int
    status: str


@router.post("/submissions", status_code=201, responses={200: {"model": NativeReceipt}})
def submit_native(
    body: NativeUpload, principal: AgentAuth, db: DbSession, response: Response
) -> NativeReceipt:
    require_scope(principal, "skills:submit")
    rate_limit(db, subject=str(principal.agent.id), action="native-submit", maximum=20)
    try:
        package_files(body.files, body.digest, body.checksums)
    except ConnectorError as error:
        raise ApiError(422, error.code, "Native skill package rejected.") from None
    agent = principal.agent
    db.execute(select(Agent.id).where(Agent.id == agent.id).with_for_update())
    query = select(NativeSubmission).where(
        NativeSubmission.agent_id == agent.id,
        NativeSubmission.category == body.category,
        NativeSubmission.slug == body.slug,
    )
    response.headers["Cache-Control"] = "no-store"
    previous = db.scalar(query.where(NativeSubmission.digest == body.digest))
    if previous:
        response.status_code = 200
        return NativeReceipt.model_validate(previous)
    latest = db.scalar(query.order_by(NativeSubmission.revision.desc()).limit(1))
    package = SkillPackage(
        digest=body.digest,
        files=body.files,
        size_bytes=sum(len(value.encode("utf-8")) for value in body.files.values()),
    )
    db.add(package)
    db.flush()
    submission = NativeSubmission(
        status=screening(body.files),
        agent_id=agent.id,
        category=body.category,
        slug=body.slug,
        digest=body.digest,
        package_id=package.id,
        revision=latest.revision + 1 if latest else 1,
        platform=agent.runtime,
        runtime_version=agent.runtime_version,
    )
    db.add(submission)
    db.flush()
    result = NativeReceipt.model_validate(submission)
    db.commit()
    return result
