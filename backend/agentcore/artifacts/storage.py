import os
import re
import stat
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from agentcore.artifacts.models import Artifact

OBJECT_NAME = re.compile(r"[a-f0-9]{32}")
STAGED_NAME = re.compile(r"\.upload-([a-f0-9]{32})-[a-zA-Z0-9_]+")


def _lock_key(artifact_id: UUID) -> int:
    return int.from_bytes(artifact_id.bytes[:8], byteorder="big", signed=True)


def lock_upload(db: Session, artifact_id: UUID) -> None:
    db.execute(select(func.pg_advisory_xact_lock(_lock_key(artifact_id))))


class SizeLimitExceeded(Exception):
    pass


class ArtifactStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def path(self, artifact_id: UUID) -> Path:
        return self.root / artifact_id.hex

    async def stage(
        self, artifact_id: UUID, chunks: AsyncIterator[bytes], limit: int
    ) -> tuple[Path, str, int]:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        digest = sha256()
        size = 0
        tmp = NamedTemporaryFile(
            mode="wb", prefix=f".upload-{artifact_id.hex}-", dir=self.root, delete=False
        )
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
        if os.name == "posix":
            directory = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        # If the connection drops during commit, retaining the object also covers a
        # commit the server applied before the client lost the response.
        db.commit()

    def purge_expired(self, db: Session, limit: int) -> int:
        from agentcore.db.models import AuditLog

        rows = list(
            db.scalars(
                select(Artifact)
                .where(Artifact.expires_at <= func.now())
                .order_by(Artifact.expires_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )
        deleted = 0
        for artifact in rows:
            try:
                with db.begin_nested():
                    db.add(
                        AuditLog(
                            action="artifact.expired", details={"artifact_id": str(artifact.id)}
                        )
                    )
                    db.delete(artifact)
                    db.flush()
            except IntegrityError as error:
                if getattr(error.orig, "sqlstate", None) != "23503":
                    raise
                continue
            deleted += 1
        return deleted

    def reconcile(self, db: Session, grace_hours: int, limit: int) -> int:
        if not self.root.is_dir():
            return 0
        deadline = (datetime.now(UTC) - timedelta(hours=grace_hours)).timestamp()
        removed = 0
        for path in self.root.iterdir():
            temporary = STAGED_NAME.fullmatch(path.name)
            if temporary:
                artifact_id = UUID(hex=temporary[1])
            elif OBJECT_NAME.fullmatch(path.name):
                artifact_id = UUID(hex=path.name)
            else:
                continue
            try:
                info = path.lstat()
                if info.st_mtime >= deadline or not stat.S_ISREG(info.st_mode):
                    continue
                with db.begin():
                    if not db.scalar(
                        select(func.pg_try_advisory_xact_lock(_lock_key(artifact_id)))
                    ):
                        continue
                    if (
                        temporary is None
                        and db.scalar(select(Artifact.id).where(Artifact.id == artifact_id))
                        is not None
                    ):
                        continue
                    path.unlink()
                removed += 1
            except OSError:
                continue
            if removed >= limit:
                break
        return removed

    def inspect(
        self, db: Session, limit: int, offset: int, *, verify_digest: bool
    ) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {"missing_file_ids": [], "corrupt_file_ids": []}
        for artifact in db.scalars(
            select(Artifact).order_by(Artifact.id).limit(limit).offset(offset)
        ):
            path = self.path(artifact.id)
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    report["missing_file_ids"].append(str(artifact.id))
                    continue
                corrupt = info.st_size != artifact.size_bytes
                if verify_digest and not corrupt:
                    with path.open("rb") as stream:
                        corrupt = file_digest(stream, "sha256").hexdigest() != artifact.sha256
            except OSError:
                report["missing_file_ids"].append(str(artifact.id))
            else:
                if corrupt:
                    report["corrupt_file_ids"].append(str(artifact.id))
        return report
