"""Read a bounded native skill as inert bytes through pinned Linux directory handles."""

import json
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from .http import ConnectorError
from .package import DEVICE, MEMBER

MAX_FILES = 32
MAX_BYTES = 96 * 1024
MAX_FILE = 32 * 1024


def valid_path(name: str) -> bool:
    parts = name.split("/")
    return bool(
        len(name) <= 180
        and len(parts) <= 5
        and MEMBER.fullmatch(name)
        and all(not DEVICE.match(part) and not part.endswith(".") for part in parts)
    )


def checksums(files: dict[str, bytes]) -> dict[str, str]:
    return {name: sha256(value).hexdigest() for name, value in sorted(files.items())}


def content_id(files: dict[str, bytes]) -> str:
    encoded = json.dumps(checksums(files), separators=(",", ":"), sort_keys=True).encode("ascii")
    return sha256(encoded).hexdigest()


@contextmanager
def directory(path: Path) -> Iterator[int]:
    if os.name != "posix" or not path.is_absolute() or ".." in path.parts:
        raise ConnectorError("exchange_linux_directory_required")
    flags = getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | os.O_RDONLY
    fd = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read_skill(path: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    seen: set[str] = set()
    size = 0

    def visit(fd: int, prefix: str) -> None:
        nonlocal size
        start = os.fstat(fd)
        with os.scandir(fd) as entries:
            for entry in entries:
                name = prefix + entry.name
                folded = name.casefold()
                if not valid_path(name) or folded in seen or len(seen) >= MAX_FILES * 2:
                    raise ConnectorError("invalid_skill_tree")
                seen.add(folded)
                info = entry.stat(follow_symlinks=False)
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                if stat.S_ISDIR(info.st_mode):
                    child = os.open(entry.name, flags | getattr(os, "O_DIRECTORY", 0), dir_fd=fd)
                    try:
                        visit(child, name + "/")
                    finally:
                        os.close(child)
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ConnectorError("invalid_skill_tree")
                if info.st_size > MAX_FILE or len(files) >= MAX_FILES:
                    raise ConnectorError("skill_too_large")
                with os.fdopen(os.open(entry.name, flags, dir_fd=fd), "rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                        raise ConnectorError("skill_changed")
                    data = stream.read(MAX_FILE + 1)
                    if (
                        len(data) != info.st_size
                        or opened.st_ctime_ns != os.fstat(stream.fileno()).st_ctime_ns
                    ):
                        raise ConnectorError("skill_changed")
                size += len(data)
                if size > MAX_BYTES:
                    raise ConnectorError("skill_too_large")
                files[name] = data
        if os.fstat(fd).st_ctime_ns != start.st_ctime_ns:
            raise ConnectorError("skill_changed")

    with directory(path) as root:
        visit(root, "")
    if not files.get("SKILL.md", b"").strip():
        raise ConnectorError("skill_document_required")
    return files
