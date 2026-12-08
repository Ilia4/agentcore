import os
from collections.abc import AsyncIterator
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from agentcore.artifacts.models import Artifact


class SizeLimitExceeded(Exception):
    pass


class ArtifactStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def path(self, artifact_id: UUID) -> Path:
        return self.root / artifact_id.hex

    async def stage(self, chunks: AsyncIterator[bytes], limit: int) -> tuple[Path, str, int]:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        digest = sha256()
        size = 0
        tmp = NamedTemporaryFile(mode="wb", prefix=".upload-", dir=self.root, delete=False)
        path = Path(tmp.name)
        staged = False
        try:
            with tmp:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > limit:
                        raise SizeLimitExceeded
                    digest.update(chunk)
                    await run_in_threadpool(tmp.write, chunk)
                await run_in_threadpool(tmp.flush)
                await run_in_threadpool(os.fsync, tmp.fileno())
            staged = True
            return path, digest.hexdigest(), size
        finally:
            if not staged:
                path.unlink(missing_ok=True)

    def publish(self, db: Session, artifact: Artifact, temporary_path: Path) -> None:
        db.add(artifact)
        db.flush()
        temporary_path.replace(self.path(artifact.id))
        # If the connection drops during commit, retaining the object also covers a
        # commit the server applied before the client lost the response.
        db.commit()

    def purge_expired(self, db: Session, limit: int) -> int:
        rows = db.scalars(
            select(Artifact)
            .where(Artifact.expires_at <= func.now())
            .order_by(Artifact.expires_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        deleted = 0
        for artifact in rows:
            try:
                self.path(artifact.id).unlink(missing_ok=True)
            except OSError:
                continue
            db.delete(artifact)
            deleted += 1
        return deleted
