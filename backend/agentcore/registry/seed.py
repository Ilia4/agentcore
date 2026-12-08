"""Load the reviewed synthetic tool catalog into an isolated local database."""

import argparse
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.connection import Database, postgres_url
from agentcore.identity.models import User
from agentcore.registry.lifecycle import (
    TRUSTED_PACKAGES,
    activate_fixture,
    audit,
    checked_package,
    fixtures_enabled,
    synthetic_project,
)
from agentcore.registry.models import Skill, SkillVersion
from agentcore.registry.packages import CheckedPackage, create_version, local_package

TOOL_ROOT = Path("tools/fixtures")


def fixture_packages(root: Path) -> list[CheckedPackage]:
    packages = []
    for tool_id, version, expected in sorted(TRUSTED_PACKAGES):
        package = local_package(root / tool_id)
        if (package.manifest.tool_id, package.manifest.version, package.digest) != (
            tool_id,
            version,
            expected,
        ):
            raise ApiError(
                422, "fixture_digest_mismatch", "Reviewed fixture digest does not match."
            )
        packages.append(package)
    return packages


def seed_catalog(
    settings: Settings, owner_name: str, project: str, packages: list[CheckedPackage]
) -> dict[str, list[str]]:
    if (
        settings.database_url is None
        or not fixtures_enabled(settings)
        or not synthetic_project(project)
        or postgres_url(settings.database_url).host not in {"127.0.0.1", "::1", "localhost"}
    ):
        raise ApiError(
            403, "fixture_scope_forbidden", "Choose an enabled local synthetic workspace."
        )
    database = Database(settings.database_url)
    report: dict[str, list[str]] = {"published": [], "existing": []}
    try:
        with database.session.begin() as db:
            owner = db.scalar(
                select(User).where(
                    User.username == owner_name, User.role_name == "admin", User.is_active.is_(True)
                )
            )
            if owner is None:
                raise ApiError(
                    404, "fixture_owner_not_found", "An active administrator is required."
                )
            for package in packages:
                name, exact = package.manifest.tool_id, package.manifest.version
                try:
                    with db.begin_nested():
                        skill, version = create_version(
                            db, owner.id, project, package, trusted_fixture=True
                        )
                except ApiError as error:
                    if error.code != "tool_version_exists":
                        raise
                    existing = db.scalar(
                        select(SkillVersion)
                        .join(Skill, Skill.id == SkillVersion.skill_id)
                        .where(
                            Skill.owner_id == owner.id,
                            Skill.project_slug == project,
                            Skill.tool_id == name,
                            SkillVersion.version == exact,
                        )
                    )
                    if (
                        existing is None
                        or existing.origin != "trusted_fixture"
                        or checked_package(db, existing).digest != package.digest
                    ):
                        raise ApiError(
                            409,
                            "fixture_version_conflict",
                            "Version already has different provenance.",
                        ) from None
                    report["existing"].append(name)
                else:
                    audit(db, owner.id, "draft_created", skill, version)
                    activate_fixture(db, settings, skill, version)
                    report["published"].append(name)
    finally:
        database.engine.dispose()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=TOOL_ROOT)
    parser.add_argument("--owner")
    parser.add_argument("--project", default="synthetic-tools")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        packages = fixture_packages(args.root)
        if args.apply:
            if not args.owner:
                parser.error("--apply requires --owner.")
            report = seed_catalog(Settings(), args.owner, args.project, packages)
        else:
            report = {"verified": [item.manifest.tool_id for item in packages]}
    except (ApiError, OSError, SQLAlchemyError, ValueError):
        parser.exit(
            2,
            "Fixture verification or import failed. Check scope, digests and database.\n",
        )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
