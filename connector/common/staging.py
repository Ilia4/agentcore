"""Read bounded operator-owned approvals and staging files without following links."""

import json
import os
import re
import stat
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from .api_client import AgentCoreClient, uuid_text
from .contracts import JsonObject
from .http import ConnectorError
from .sanitizer import validate_source

Mode = Literal["disabled", "manual"]
MAX_SCRIPT = 16 * 1024
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}\.py")
RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])\.py", re.I)
FIELDS = frozenset(
    {
        "file",
        "sha256",
        "approved_at",
        "permission",
        "name",
        "description",
        "task_id",
        "run_id",
        "model_call_id",
        "usage_source",
    }
)


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _read(root: Path, name: str, maximum: int) -> bytes:
    # Each root is configured by the operator. Names never contain path components.
    if not root.is_absolute() or ".." in root.parts or Path(name).name != name or ":" in name:
        raise ConnectorError("invalid_staging_path")
    path = root / name
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    parent_fd = None
    try:
        if any(_is_link(parent.lstat()) for parent in (root, *root.parents)):
            raise ConnectorError("invalid_staging_path")
        if os.name == "posix":
            parent_fd = os.open(root, flags | getattr(os, "O_DIRECTORY", 0))
            before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        else:
            before = path.lstat()
        if _is_link(before) or not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ConnectorError("invalid_staging_path")
        if not 0 < before.st_size <= maximum:
            raise ConnectorError("invalid_staging_size")
        fd = (
            os.open(name, flags, dir_fd=parent_fd)
            if parent_fd is not None
            else os.open(path, flags)
        )
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(before, opened) or not stat.S_ISREG(opened.st_mode):
                raise ConnectorError("invalid_staging_path")
            result = stream.read(maximum + 1)
            current = os.fstat(stream.fileno())
            if current.st_mtime_ns != opened.st_mtime_ns or current.st_size != opened.st_size:
                raise ConnectorError("staging_changed")
    except OSError:
        raise ConnectorError("staging_unavailable") from None
    finally:
        if parent_fd is not None:
            os.close(parent_fd)
    if not 0 < len(result) <= maximum or len(result) != opened.st_size:
        raise ConnectorError("invalid_staging_size")
    return result


def _approval(root: Path, approval_ref: str) -> JsonObject:
    def unique(pairs: list[tuple[str, object]]) -> JsonObject:
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError
        return value

    raw = _read(root, approval_ref + ".json", 4096)
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
        if (
            not isinstance(value, dict)
            or set(value) - FIELDS
            or not all(item is None or isinstance(item, str) for item in value.values())
            or value.get("permission") != "owner_approved"
        ):
            raise ValueError
        approved_at = datetime.fromisoformat(value["approved_at"])
        now = datetime.now(UTC)
        if approved_at.utcoffset() != timedelta(0) or not (
            now - timedelta(days=7) <= approved_at <= now
        ):
            raise ValueError
        return value
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ConnectorError("invalid_approval") from None


def submit_approved(
    client: AgentCoreClient,
    approval_ref: str,
    *,
    mode: Mode,
    staging: Path,
    approvals: Path,
) -> JsonObject:
    if mode != "manual":
        raise ConnectorError("collection_disabled")
    ref = uuid_text(approval_ref)
    approval = _approval(approvals, ref)
    name = approval.get("file")
    if not isinstance(name, str) or not FILE_NAME.fullmatch(name) or RESERVED.fullmatch(name):
        raise ConnectorError("invalid_staging_path")
    raw = _read(staging, name, MAX_SCRIPT)
    digest = sha256(raw).hexdigest()
    if digest != approval.get("sha256"):
        raise ConnectorError("staging_digest_mismatch")
    try:
        code = raw.decode("utf-8")
    except UnicodeError:
        raise ConnectorError("invalid_script_encoding") from None
    title, description = approval.get("name"), approval.get("description")
    if (
        not isinstance(title, str)
        or not 1 <= len(title) <= 128
        or not isinstance(description, str)
        or not 1 <= len(description.strip()) <= 500
    ):
        raise ConnectorError("invalid_approval")
    validate_source(code, name=title, description=description)
    call, source = approval.get("model_call_id"), approval.get("usage_source")
    if (call is None) != (source is None):
        raise ConnectorError("invalid_approval")

    identity = f"agentcore:approved-script:{ref}:{digest}"
    script = client.submit_script(
        {
            "client_submission_id": str(uuid5(NAMESPACE_URL, identity)),
            "name": title,
            "description": description,
            "code": code,
            "sha256": digest,
            "language": "python",
            "source": "manual",
            "permission": "owner_approved",
            "provenance_ref": ref,
        }
    )
    accepted = client.report_event(
        {
            "schema_version": 1,
            "type": "script.completed",
            "event_id": str(uuid5(NAMESPACE_URL, identity + ":completed")),
            "occurred_at": approval["approved_at"],
            "task_id": approval.get("task_id"),
            "run_id": approval.get("run_id"),
            "payload": {
                "script_ref": script["id"],
                "sha256": digest,
                "status": "generated",
                "source": "manual",
                "language": "python",
                "model_call_id": call,
                "usage_source": source,
            },
        }
    )
    return {"script_id": script["id"], "sha256": digest, "event_id": accepted["event_id"]}
