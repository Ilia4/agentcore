import ast
import json
import re
from dataclasses import dataclass
from hashlib import sha256
from itertools import chain, islice
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.gateway.events import KNOWN_SECRET
from agentcore.registry.manifest import Manifest
from agentcore.registry.models import Skill, SkillPackage, SkillPermission, SkillVersion

REQUIRED_FILES = frozenset(
    {"manifest.json", "main.py", "requirements.lock", "README.md", "tests/test_main.py"}
)
TEST_FILE = re.compile(r"tests/test_[a-z0-9_]{1,48}\.py")
MAX_FILE_BYTES = 64 * 1024
MAX_PACKAGE_BYTES = 192 * 1024
MAX_FILES = 12


@dataclass(frozen=True)
class CheckedPackage:
    files: dict[str, str]
    manifest: Manifest
    digest: str
    size_bytes: int


def package_digest(files: dict[str, str]) -> str:
    hasher = sha256(b"agentcore-package-v1\x00")
    for path, content in sorted(files.items()):
        name, raw = path.encode("ascii"), content.encode("utf-8")
        hasher.update(len(name).to_bytes(4, "big"))
        hasher.update(name)
        hasher.update(len(raw).to_bytes(8, "big"))
        hasher.update(raw)
    return hasher.hexdigest()


def unique_object(items: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("JSON object has duplicate keys.")
    return result


def allowed_name(name: str) -> bool:
    return name in REQUIRED_FILES or TEST_FILE.fullmatch(name) is not None


def check_package(files: dict[str, str], expected_digest: str | None = None) -> CheckedPackage:
    if (
        len(files) > MAX_FILES
        or not REQUIRED_FILES <= files.keys()
        or not all(allowed_name(name) for name in files)
    ):
        raise ApiError(422, "invalid_package_paths", "Package paths or files are invalid.")
    try:
        sizes = [len(value.encode("utf-8")) for value in files.values()]
        if any("\x00" in value or KNOWN_SECRET.search(value) for value in files.values()):
            raise ValueError
        if sum(sizes) > MAX_PACKAGE_BYTES or max(sizes) > MAX_FILE_BYTES:
            raise ApiError(413, "package_too_large", "Package exceeds the size limit.")
        manifest = Manifest.model_validate(
            json.loads(files["manifest.json"], object_pairs_hook=unique_object)
        )
        locked = {f"{item.name}=={item.version}" for item in manifest.dependencies}
        lines = [
            line.strip()
            for line in files["requirements.lock"].splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if len(set(lines)) != len(lines) or set(lines) != locked or not files["README.md"].strip():
            raise ValueError
        for path, source in files.items():
            if path.endswith(".py"):
                tree = ast.parse(source)
                if path == "main.py" and not any(
                    isinstance(node, ast.FunctionDef) and node.name == "run" for node in tree.body
                ):
                    raise ValueError
    except (UnicodeError, RecursionError, SyntaxError, ValueError, ValidationError):
        raise ApiError(
            422, "invalid_package", "Manifest, lock file or package content is invalid."
        ) from None
    digest = package_digest(files)
    if expected_digest is not None and digest != expected_digest:
        raise ApiError(422, "package_digest_mismatch", "Package digest does not match.")
    return CheckedPackage(dict(files), manifest, digest, sum(sizes))


def local_package(root: Path) -> CheckedPackage:
    if root.is_symlink() or root.is_junction() or not root.is_dir():
        raise ApiError(422, "invalid_package_paths", "Package directory is invalid.")
    tests = root / "tests"
    if tests.is_symlink() or tests.is_junction() or not tests.is_dir():
        raise ApiError(422, "invalid_package_paths", "Tests directory is invalid.")
    paths = list(
        islice(
            chain((path for path in root.iterdir() if path != tests), tests.iterdir()),
            MAX_FILES + 1,
        )
    )
    if len(paths) > MAX_FILES:
        raise ApiError(422, "invalid_package_paths", "Package contains too many files.")
    files = {}
    try:
        for path in paths:
            name = path.relative_to(root).as_posix()
            if (
                path.is_symlink()
                or path.is_junction()
                or not path.is_file()
                or not allowed_name(name)
            ):
                raise ApiError(422, "invalid_package_paths", "Package paths or files are invalid.")
            with path.open("rb") as stream:
                raw = stream.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                raise ApiError(413, "package_too_large", "Package exceeds the size limit.")
            files[name] = raw.decode("utf-8")
    except (OSError, UnicodeError):
        raise ApiError(422, "invalid_package", "Package source could not be read.") from None
    return check_package(files)


def create_version(
    db: Session,
    owner: UUID,
    project: str,
    package: CheckedPackage,
    *,
    trusted_fixture: bool = False,
) -> tuple[Skill, SkillVersion]:
    manifest = package.manifest
    db.execute(
        insert(Skill)
        .values(owner_id=owner, project_slug=project, tool_id=manifest.tool_id)
        .on_conflict_do_nothing(constraint="uq_skills_scope_tool")
    )
    skill = db.scalar(
        select(Skill)
        .where(
            Skill.owner_id == owner,
            Skill.project_slug == project,
            Skill.tool_id == manifest.tool_id,
        )
        .with_for_update()
    )
    assert skill is not None
    if (
        db.scalar(
            select(SkillVersion.id).where(
                SkillVersion.skill_id == skill.id, SkillVersion.version == manifest.version
            )
        )
        is not None
    ):
        raise ApiError(409, "tool_version_exists", "This tool version already exists.")
    stored = SkillPackage(digest=package.digest, files=package.files, size_bytes=package.size_bytes)
    db.add(stored)
    db.flush()
    version_id = uuid4()
    for permission in manifest.required_permissions:
        db.add(SkillPermission(version_id=version_id, permission=permission))
    db.flush()
    version = SkillVersion(
        id=version_id,
        skill_id=skill.id,
        package_id=stored.id,
        version=manifest.version,
        manifest=manifest.model_dump(mode="json"),
        origin="trusted_fixture" if trusted_fixture else "draft_upload",
    )
    db.add(version)
    db.flush()
    return skill, version
