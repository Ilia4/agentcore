import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from test_skill_manifest import sample_manifest

from agentcore.api.errors import ApiError
from agentcore.artifacts.storage import ArtifactStore
from agentcore.db.connection import Database
from agentcore.identity.models import User
from agentcore.registry.models import SkillPackage, SkillPermission, SkillVersion
from agentcore.registry.packages import check_package, create_version, local_package, package_digest


def sample_files(tool_id="synthetic_count", version="1.0.0", **fields):
    manifest = {**sample_manifest(tool_id, version), **fields}
    return {
        "manifest.json": json.dumps(manifest, ensure_ascii=False),
        "main.py": "def run(parameters):\n    return {'count': len(parameters['rows'])}\n",
        "requirements.lock": "# No runtime dependencies.\n",
        "README.md": "# Synthetic count\n",
        "tests/test_main.py": "def test_fixture():\n    assert 1 + 1 == 2\n",
    }


@pytest.mark.parametrize(
    "filename",
    [
        "../main.py",
        "tests/../../bad.py",
        "main.exe",
        "C:/bad.py",
        "tests\\test_extra.py",
        "tests/test_Extra.py",
    ],
)
def test_package_rejects_bad_names(filename):
    with pytest.raises(ApiError, match="invalid_package_paths"):
        check_package({**sample_files(), filename: "content"})


def test_stable_digest_covers_paths_and_all_bytes_and_rejects_tampering():
    files = sample_files()
    digest = package_digest(files)
    assert package_digest(dict(reversed(list(files.items())))) == digest
    assert package_digest({**files, "tests/test_extra.py": files["tests/test_main.py"]}) != digest
    with pytest.raises(ApiError, match="package_digest_mismatch"):
        check_package({**files, "README.md": files["README.md"] + "\n"}, digest)


def test_local_package_rejects_symlink_before_reading(tmp_path):
    for name, value in sample_files().items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")
    main = tmp_path / "main.py"
    main.rename(tmp_path / "real.py")
    try:
        main.symlink_to(tmp_path / "real.py")
    except OSError:
        pytest.skip("This OS session cannot create symbolic links.")
    with pytest.raises(ApiError, match="invalid_package_paths"):
        local_package(tmp_path)


def test_scoped_concurrent_versions_and_database_guards(migrated_db, tmp_path):
    database = Database(migrated_db)
    with database.session.begin() as db:
        user = User(username="synthetic-registry-owner", role_name="admin", password_hash="fixture")
        db.add(user)
    first = check_package(sample_files(required_permissions=["artifacts:read"]))
    barrier = Barrier(2, timeout=10)

    def store(_):
        barrier.wait()
        try:
            with database.session.begin() as db:
                _, version = create_version(db, user.id, "synthetic-alpha", first)
        except ApiError as error:
            assert error.status == 409
            return None
        return version.id

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(store, range(2)))
    assert ids.count(None) == 1
    with database.session.begin() as db:
        version = db.get(SkillVersion, next(value for value in ids if value))
        version.status = "published"
        package_id = version.package_id
        version_id = version.id
        assert db.scalar(select(SkillPermission.permission)) == "artifacts:read"
        _, other = create_version(db, user.id, "synthetic-beta", first)
        assert other.package_id != package_id
        second = check_package(sample_files(version="1.1.0", required_permissions=[]))
        _, updated = create_version(db, user.id, "synthetic-alpha", second)
        assert updated.manifest["required_permissions"] == []
    with pytest.raises(IntegrityError), database.session.begin() as db:
        db.execute(
            update(SkillPackage).where(SkillPackage.id == package_id).values(digest="a" * 64)
        )
    with pytest.raises(IntegrityError), database.session.begin() as db:
        db.execute(
            update(SkillVersion).where(SkillVersion.id == version_id).values(version="2.0.0")
        )
    with pytest.raises(IntegrityError), database.session.begin() as db:
        db.add(SkillPermission(version_id=version_id, permission="network:egress"))
    with database.session.begin() as db:
        assert ArtifactStore(tmp_path).purge_expired(db, 100) == 0
        assert db.get(SkillPackage, package_id).digest == first.digest
    database.engine.dispose()
