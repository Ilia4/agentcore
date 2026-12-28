"""Operator-controlled Linux install. Only pinned, released documentation is accepted."""

import argparse
import ctypes
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from uuid import UUID

from ..common.helper import Configuration, Helper
from ..common.http import ConnectorError
from ..common.native_package import package_files
from ..common.skill_tree import content_id, directory, read_skill, windows_folder
from ..common.staging import _read
from ..install import private_state

PIN = re.compile("[a-f0-9]{64}")


def install(
    profile: Path,
    identity: UUID,
    digest: str,
    files: dict[str, str],
    hashes: dict[str, str],
    previous: str | None,
) -> Path:
    if not PIN.fullmatch(digest) or set(files) != {"SKILL.md"}:
        raise ConnectorError("unsupported_native_install")
    package_files(files, digest, hashes)
    target = profile / "skills" / f"agentcore-{identity}"
    if os.name == "nt":
        # Windows rename is no-replace. Managed updates still require Linux EXCHANGE.
        if previous:
            raise ConnectorError("atomic_update_requires_linux")
        with windows_folder(target.parent):
            with TemporaryDirectory(dir=profile, prefix=".native-") as work:
                slot = Path(work) / "candidate"
                slot.mkdir()
                (slot / "SKILL.md").write_bytes(files["SKILL.md"].encode())
                try:
                    slot.rename(target)
                except OSError:
                    raise ConnectorError("skill_directory_conflict") from None
        return target
    with directory(target.parent) as fd:
        temp = mkdtemp(dir=profile, prefix=".native-")
        try:
            stage = Path(temp)
            (stage / "SKILL.md").write_bytes(files["SKILL.md"].encode())
            if previous and content_id(read_skill(target)) != previous:
                raise ConnectorError("local_skill_changed")
            # Linux NOREPLACE for fresh installs, EXCHANGE for reviewed updates.
            with directory(profile) as parent:
                rename = ctypes.CDLL(None, use_errno=True).renameat2
                if rename(
                    parent,
                    os.fsencode(stage.name),
                    fd,
                    os.fsencode(target.name),
                    2 if previous else 1,
                ):
                    raise ConnectorError("skill_directory_conflict")
                if previous:
                    # Preserve the old directory even if a concurrent writer changed it.
                    retained = profile / f".previous-{identity}-{stage.name}"
                    if rename(
                        parent, os.fsencode(stage.name), parent, os.fsencode(retained.name), 1
                    ):
                        raise ConnectorError("backup_failed")
        finally:
            if not previous or Path(temp).exists():
                # Avoid recursive deletion of any directories moved by other writers.
                if Path(temp).exists() and not previous:
                    (Path(temp) / "SKILL.md").unlink(missing_ok=True)
                    Path(temp).rmdir()
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--profile-dir", type=Path, required=True)
    parser.add_argument("--id", type=UUID, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--previous")
    args = parser.parse_args()
    try:
        state = private_state(args.state_dir)
        helper = Helper(Configuration.load(state / "config.json"))
        agent = helper.identity(helper.client)
        if agent["runtime"] != "hermes" or agent["runtime_version"] != "0.21.5":
            raise ConnectorError("unsupported_hermes_runtime")
        pins = _read(state, "native-pins.txt", 8192).decode("ascii").splitlines()
        if f"{agent['id']} {args.profile_dir} {args.id} {args.sha256}" not in pins:
            raise ConnectorError("skill_install_denied")
        result = helper.client.fetch_native(str(args.id), args.sha256)
        if result["digest"] != args.sha256 or result["id"] != str(args.id):
            raise ConnectorError("invalid_response")
        print(
            install(
                args.profile_dir,
                args.id,
                args.sha256,
                result["files"],
                result["checksums"],
                args.previous,
            )
        )
    except (ConnectorError, OSError, ValueError, AttributeError) as error:
        parser.exit(1, getattr(error, "code", "install_unavailable") + "\n")


if __name__ == "__main__":
    main()
