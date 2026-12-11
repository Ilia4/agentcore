"""Verify an explicitly pinned AgentCore installation archive before reading its files."""

import json
import re
import stat
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .http import ConnectorError

MAX_ARCHIVE_BYTES = 2 * 1024 * 1024
MAX_CONTENT_BYTES = 4 * 1024 * 1024
DIGEST = re.compile(r"[a-f0-9]{64}")
MEMBER = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*")
DEVICE = re.compile(r"(?i)(?:aux|nul|prn|con|com[0-9]|lpt[0-9])(?:[.]|$)")
RESERVED = {"manifest.json", "SHA256SUMS"}


def verify_archive(path: Path, digest: str) -> dict[str, bytes]:
    if not DIGEST.fullmatch(digest):
        raise ConnectorError("invalid_package_digest")
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_ARCHIVE_BYTES + 1)
        if len(data) > MAX_ARCHIVE_BYTES or sha256(data).hexdigest() != digest:
            raise ConnectorError("package_integrity_failed")
        with ZipFile(BytesIO(data)) as archive:
            info = archive.infolist()
            names = {item.filename.casefold() for item in info}
            total = sum(item.file_size for item in info)
            if (
                len(info) != len(names)
                or len(info) > 160
                or total > MAX_CONTENT_BYTES
                or any(
                    not MEMBER.fullmatch(item.filename)
                    or item.is_dir()
                    or stat.S_ISLNK(item.external_attr >> 16)
                    or any(
                        part.endswith(".") or DEVICE.match(part)
                        for part in item.filename.split("/")
                    )
                    for item in info
                )
            ):
                raise ValueError
            files = {item.filename: archive.read(item) for item in info}
        manifest = json.loads(files["manifest.json"])
        if (
            not isinstance(manifest, dict)
            or manifest["format"] != 1
            or manifest["kind"] not in {"connector", "bridge"}
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", manifest["version"])
            or manifest["api_versions"] != ["v1"]
            or manifest["runtime"]["name"] != "hermes"
            or manifest["files"]
            != {name: len(content) for name, content in files.items() if name not in RESERVED}
        ):
            raise ValueError
        expected = "".join(
            f"{sha256(content).hexdigest()}  {name}\n"
            for name, content in sorted(files.items())
            if name != "SHA256SUMS"
        )
        if files["SHA256SUMS"] != expected.encode("ascii"):
            raise ValueError
        return files
    except (OSError, KeyError, ValueError, TypeError, RecursionError, BadZipFile, RuntimeError):
        raise ConnectorError("invalid_package") from None
