from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.models import AuditLog
from agentcore.gateway.registry import PROJECT_PATTERN
from agentcore.registry.models import Skill, SkillActive, SkillPackage, SkillVersion
from agentcore.registry.packages import package_digest

TRUSTED_PACKAGES = frozenset(
    {
        (
            "aggregate_table",
            "1.0.0",
            "44fb1f95a9620b4d9feaed64342b8d660ab9aef1e20908bbda6af40e70d9b23b",
        ),
        (
            "compare_columns",
            "1.0.0",
            "60d3af49e91cb503a4afdc45378312fdff8a9ffcc2e34f318019e841987dbd15",
        ),
        (
            "merge_tables",
            "1.0.0",
            "565ef658ceac1ccda7964ded6ecbdb417a4a4baab145714c259aa99a4cc35da2",
        ),
    }
)


def fixtures_enabled(settings: Settings) -> bool:
    return settings.registry_fixture_mode and settings.environment in {"development", "test"}


def synthetic_project(project: str) -> bool:
    return project.startswith("synthetic-") and PROJECT_PATTERN.fullmatch(project) is not None


def audit(
    db: Session, actor: UUID, action: str, skill: Skill, version: SkillVersion | None = None
) -> None:
    details = {"skill_id": str(skill.id), "project": skill.project_slug}
    if version is not None:
        details["version_id"] = str(version.id)
        details["version"] = version.version
    db.add(AuditLog(actor_id=actor, action=f"registry.{action}", details=details))


def lock_owned_tool(db: Session, actor: UUID, tool_id: UUID) -> Skill:
    skill = db.scalar(
        select(Skill).where(Skill.id == tool_id, Skill.owner_id == actor).with_for_update()
    )
    if skill is None:
        raise ApiError(404, "tool_not_found", "Tool was not found.")
    return skill


def exact_version(db: Session, skill: Skill, version: str) -> SkillVersion:
    result = db.scalar(
        select(SkillVersion).where(
            SkillVersion.skill_id == skill.id, SkillVersion.version == version
        )
    )
    if result is None:
        raise ApiError(404, "tool_version_not_found", "Tool version was not found.")
    return result


def checked_package(db: Session, version: SkillVersion) -> SkillPackage:
    package = db.get(SkillPackage, version.package_id)
    if package is None or package_digest(package.files) != package.digest:
        raise ApiError(
            409, "package_integrity_failed", "Tool package failed integrity verification."
        )
    return package


def activate_fixture(db: Session, settings: Settings, skill: Skill, version: SkillVersion) -> None:
    package = checked_package(db, version)
    if (
        not fixtures_enabled(settings)
        or not synthetic_project(skill.project_slug)
        or version.origin != "trusted_fixture"
        or version.status != "draft"
        or (skill.tool_id, version.version, package.digest) not in TRUSTED_PACKAGES
    ):
        raise ApiError(
            403, "publication_blocked", "Only approved synthetic fixture packages are available."
        )
    version.status = "published"
    active = db.get(SkillActive, skill.id)
    if active is None:
        db.add(SkillActive(skill_id=skill.id, version_id=version.id))
    else:
        active.version_id = version.id
    audit(db, skill.owner_id, "fixture_published", skill, version)


def disable_tool(db: Session, skill: Skill) -> None:
    if skill.enabled:
        skill.enabled = False
        audit(db, skill.owner_id, "disabled", skill)


def mark_version(db: Session, skill: Skill, version: SkillVersion, target: str) -> None:
    if version.status == target:
        return
    if version.status == "revoked" or (target == "deprecated" and version.status != "published"):
        raise ApiError(409, "invalid_tool_transition", "Version cannot enter that state.")
    version.status = target
    audit(db, skill.owner_id, target, skill, version)


def rollback_tool(db: Session, skill: Skill, target: SkillVersion) -> None:
    active = db.get(SkillActive, skill.id)
    current = db.get(SkillVersion, active.version_id) if active else None
    if (
        active is None
        or current is None
        or target.status != "published"
        or target.created_at >= current.created_at
    ):
        raise ApiError(409, "rollback_not_allowed", "Choose an earlier published version.")
    checked_package(db, target)
    active.version_id = target.id
    audit(db, skill.owner_id, "rolled_back", skill, target)
