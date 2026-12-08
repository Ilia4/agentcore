"""Import an explicit, locally authored synthetic manifest without executing its files."""

import argparse
import json
from getpass import getpass
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.connection import Database, postgres_url
from agentcore.gateway.keys import authenticate_agent, require_scope
from agentcore.scripts.sanitation import scan_python
from agentcore.scripts.service import DIGEST_PATTERN, MAX_CODE_BYTES, Submission, submit


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^SY-(?:0[1-9]|1[0-9]|2[0-4])(?:-[a-z]+)?$")
    name: str = Field(min_length=1, max_length=128)
    script: str = Field(max_length=180)
    fixture: str = Field(max_length=180)
    origin: Literal["m00-synthetic-corpus"]
    sha256: str = Field(pattern=DIGEST_PATTERN)


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: Literal["agentcore-m00-synthetic-v1"]
    entries: list[Entry] = Field(min_length=1, max_length=50)


def read_limited(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("File exceeds export limit.")
    return raw


def local_file(root: Path, relative: str, suffix: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or path.drive or ".." in path.parts or path.suffix != suffix:
        raise ValueError("Invalid manifest path.")
    resolved = (root / path).resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError("Manifest path leaves the dataset.")
    return resolved


def prepare(root: Path, entry: Entry) -> Submission:
    raw = read_limited(local_file(root, entry.script, ".py"), MAX_CODE_BYTES)
    if sha256(raw).hexdigest() != entry.sha256:
        raise ValueError("Digest mismatch.")
    fixture = json.loads(
        read_limited(local_file(root, entry.fixture, ".json"), 65536).decode("utf-8")
    )
    if not isinstance(fixture, dict) or set(fixture) != {"input", "expected"}:
        raise ValueError("Invalid fixture.")
    code = raw.decode("utf-8")
    description = f"Synthetic fixture {entry.id}. {entry.name}"
    scan_python(code, entry.name, description)
    identity = f"agentcore-m00-synthetic-v1:{entry.id}"
    return Submission(
        client_submission_id=uuid5(NAMESPACE_URL, identity),
        provenance_ref=uuid5(NAMESPACE_URL, identity + ":provenance"),
        name=entry.name,
        description=description,
        code=code,
        language="python",
        sha256=entry.sha256,
        source="synthetic",
        permission="synthetic",
    )


def import_manifest(
    path: Path, limit: int, settings: Settings, token: str | None = None
) -> dict[str, list[str]]:
    if not 1 <= limit <= 50:
        raise ValueError("Use a limit between 1 and 50.")
    manifest = Manifest.model_validate_json(read_limited(path, 65536).decode("utf-8"))
    if len(manifest.entries) > limit or len({entry.id for entry in manifest.entries}) != len(
        manifest.entries
    ):
        raise ValueError("Manifest exceeds the entry limit or repeats an ID.")
    root = path.resolve().parent
    database = None
    if token is not None:
        if settings.database_url is None or postgres_url(settings.database_url).host not in {
            "127.0.0.1",
            "::1",
            "localhost",
        }:
            raise ValueError("The synthetic import requires a local PostgreSQL database.")
        database = Database(settings.database_url)

    report: dict[str, list[str]] = {"accepted": [], "rejected": [], "duplicate": []}
    seen: set[str] = set()
    try:
        if database is not None:
            with database.session() as db:
                principal = authenticate_agent(db, token)
                require_scope(principal, "scripts:submit")
                if not (principal.agent.project_slug or "").startswith("synthetic-"):
                    raise ValueError("Use a dedicated synthetic project.")
        for entry in manifest.entries:
            try:
                body = prepare(root, entry)
                if database is not None:
                    with database.session.begin() as db:
                        principal = authenticate_agent(db, token)
                        require_scope(principal, "scripts:submit")
                        _, created = submit(
                            db,
                            principal.agent,
                            body,
                            settings.script_retention_hours,
                            local_synthetic=True,
                        )
                else:
                    created = body.sha256 not in seen
                    seen.add(body.sha256)
            except (ApiError, OSError, UnicodeError, ValueError):
                report["rejected"].append(entry.id)
            else:
                report["accepted" if created else "duplicate"].append(entry.id)
    finally:
        if database is not None:
            database.engine.dispose()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=30)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        token = getpass("Synthetic agent API key: ") if args.apply else None
        report = import_manifest(args.manifest, args.limit, Settings(), token)
    except (ApiError, OSError, ValidationError, ValueError):
        parser.exit(2, "Import configuration or manifest is invalid.\n")
    print(json.dumps({"dry_run": args.dry_run, **report}, indent=2))
    if report["rejected"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
