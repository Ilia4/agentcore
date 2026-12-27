"""Canonical text package validated on both sides of the Skill Exchange API."""

import re
from pathlib import PurePosixPath

from .http import ConnectorError
from .sanitizer import BLOCKED
from .skill_tree import MAX_BYTES, MAX_FILE, MAX_FILES, checksums, content_id, valid_path

SLUG = re.compile(r"[a-z][a-z0-9_-]{0,62}")
TYPES = {".md", ".py", ".sh", ".json", ".toml", ".yaml", ".yml", ".jinja", ".j2", ".tmpl"}
PRIVATE = re.compile(
    r"(?:^|[./_-])(?:chat|history|transcript|credential|password|session|secret|private|"
    r"customer|employee|token|key)s?(?:[./_-]|$)",
    re.I,
)


SENSITIVE = re.compile(
    r"\b(?:password|passwd|secret|api[_ -]?key|token|authorization|пароль|ключ доступа)"
    r"""["']?\s*[:=]|\b\d{8,12}:[\w-]{30,}|\b(?:user|assistant|пользователь|ассистент)\s*:""",
    re.I,
)


def package_files(files: dict[str, str], digest: str, hashes: dict[str, str]) -> None:
    if not 1 <= len(files) <= MAX_FILES or not files.get("SKILL.md", "").strip():
        raise ConnectorError("invalid_native_package")
    encoded: dict[str, bytes] = {}
    paths: dict[str, str] = {}
    size = 0
    for name, value in files.items():
        path = PurePosixPath(name)
        if (
            not valid_path(name)
            or PRIVATE.search(name)
            or (path.suffix.lower() not in TYPES and path.name != "requirements.txt")
            or BLOCKED.search(name)
            or SENSITIVE.search(value)
            or BLOCKED.search(value)
            or any(ord(char) < 32 and char not in "\r\n\t" for char in value)
        ):
            raise ConnectorError("native_content_blocked")
        for part in (path, *path.parents):
            key = str(part).casefold()
            if paths.setdefault(key, str(part)) != str(part) or (
                part != path and str(part) in files
            ):
                raise ConnectorError("invalid_native_package")
        try:
            data = value.encode("utf-8")
        except UnicodeError:
            raise ConnectorError("invalid_skill_encoding") from None
        size += len(data)
        if len(data) > MAX_FILE or size > MAX_BYTES:
            raise ConnectorError("skill_too_large")
        encoded[name] = data
    if hashes != checksums(encoded) or digest != content_id(encoded):
        raise ConnectorError("native_digest_mismatch")
