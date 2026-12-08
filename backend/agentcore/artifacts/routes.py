from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from agentcore.api.errors import ApiError
from agentcore.artifacts.models import Artifact
from agentcore.artifacts.storage import ArtifactStore, SizeLimitExceeded, lock_upload
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.db.models import AuditLog
from agentcore.identity.sessions import Authenticated, CsrfProtected, require_roles

router = APIRouter(prefix="/api/v1/artifacts", tags=["artifacts"])
ACCEPTED_TYPES = frozenset(
    {
        "application/json",
        "application/octet-stream",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "text/csv",
        "text/plain",
    }
)


class ArtifactInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_id: UUID
    sha256: str
    size_bytes: int
    content_type: str
    created_at: datetime
    expires_at: datetime


@router.post("", status_code=201, dependencies=[Depends(require_roles("admin", "reviewer"))])
async def upload(
    request: Request, response: Response, principal: CsrfProtected, db: DbSession
) -> ArtifactInfo:
    settings: Settings = request.app.state.settings
    store: ArtifactStore = request.app.state.artifacts
    content_type = request.headers.get("content-type", "application/octet-stream")
    media_type = content_type.partition(";")[0].strip().lower()
    if media_type not in ACCEPTED_TYPES:
        raise ApiError(415, "unsupported_media_type", "Artifact media type is unsupported.")
    if (length := request.headers.get("content-length")) is not None:
        if not length.isascii() or not length.isdecimal() or len(length) > 20:
            raise ApiError(400, "invalid_content_length", "Invalid content length.")
        if int(length) > settings.artifact_max_bytes:
            raise ApiError(413, "artifact_too_large", "Artifact exceeds the upload limit.")
    artifact_id = uuid4()
    await run_in_threadpool(lock_upload, db, artifact_id)
    try:
        staged, digest, size = await store.stage(
            artifact_id, request.stream(), settings.artifact_max_bytes
        )
    except SizeLimitExceeded:
        raise ApiError(413, "artifact_too_large", "Artifact exceeds the upload limit.") from None
    try:
        artifact = Artifact(
            id=artifact_id,
            owner_id=principal.user.id,
            sha256=digest,
            size_bytes=size,
            content_type=media_type,
            expires_at=datetime.now(UTC) + timedelta(hours=settings.artifact_retention_hours),
        )
        await run_in_threadpool(store.publish, db, artifact, staged)
    finally:
        staged.unlink(missing_ok=True)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"/api/v1/artifacts/{artifact.id}"
    return ArtifactInfo.model_validate(artifact)


def _owned_artifact(db: DbSession, artifact_id: UUID, owner_id: UUID) -> Artifact:
    artifact = db.scalar(
        select(Artifact).where(
            Artifact.id == artifact_id,
            Artifact.owner_id == owner_id,
            Artifact.expires_at > func.now(),
        )
    )
    if artifact is None:
        raise ApiError(404, "artifact_not_found", "Artifact not found.")
    return artifact


@router.get("/{artifact_id}")
def metadata(
    artifact_id: UUID, response: Response, principal: Authenticated, db: DbSession
) -> ArtifactInfo:
    artifact = _owned_artifact(db, artifact_id, principal.user.id)
    response.headers["Cache-Control"] = "no-store"
    return ArtifactInfo.model_validate(artifact)


@router.get("/{artifact_id}/content")
def download(
    artifact_id: UUID, request: Request, principal: Authenticated, db: DbSession
) -> StreamingResponse:
    artifact = _owned_artifact(db, artifact_id, principal.user.id)
    store: ArtifactStore = request.app.state.artifacts
    path = store.path(artifact.id)
    try:
        if path.is_symlink():
            raise FileNotFoundError
        file = path.open("rb")
    except OSError:
        raise ApiError(404, "artifact_not_found", "Artifact not found.") from None

    def content() -> Iterator[bytes]:
        with file:
            while chunk := file.read(64 * 1024):
                yield chunk

    return StreamingResponse(
        content(),
        media_type=artifact.content_type,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="{artifact.id}.bin"',
            "Content-Length": str(artifact.size_bytes),
        },
        background=BackgroundTask(file.close),
    )


@router.delete("/{artifact_id}", status_code=204)
def remove_artifact(artifact_id: UUID, principal: CsrfProtected, db: DbSession) -> None:
    artifact = db.scalar(
        select(Artifact)
        .where(Artifact.id == artifact_id, Artifact.owner_id == principal.user.id)
        .with_for_update()
    )
    if artifact is None:
        raise ApiError(404, "artifact_not_found", "Artifact not found.")
    db.add(
        AuditLog(
            actor_id=principal.user.id,
            action="artifact.deleted",
            details={"artifact_id": str(artifact_id)},
        )
    )
    db.delete(artifact)
    try:
        db.commit()
    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) != "23503":
            raise
        raise ApiError(409, "artifact_referenced", "Artifact has active references.") from None
