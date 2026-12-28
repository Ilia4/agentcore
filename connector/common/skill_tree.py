"""Read a bounded native skill as inert bytes through pinned Linux directory handles."""

import json
import os
import stat
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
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
def windows_folder(path: Path) -> Iterator[Path]:
    """Pin each local NT directory against rename. No junction or share traversal."""
    import ctypes
    from ctypes import wintypes

    if (
        sys.platform != "win32"
        or not path.is_absolute()
        or ".." in path.parts
        or len(path.drive) != 2
        or ":" in str(path)[2:]
    ):
        raise ConnectorError("unsupported_skill_directory")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    with ExitStack() as stack:
        for folder in (*reversed(path.parents), path):
            # OPEN_EXISTING, OPEN_REPARSE_POINT, BACKUP_SEMANTICS, no FILE_SHARE_DELETE
            h = create(str(folder), 128, 3, None, 3, 0x02200000, None)
            if h in (None, ctypes.c_void_p(-1).value):
                raise ConnectorError("invalid_skill_directory")
            stack.callback(close, h)
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
                raise ConnectorError("invalid_skill_directory")
        yield path


@contextmanager
def listing(path: Path) -> Iterator[Iterator[os.DirEntry[str]]]:
    """Pin the approved category before enumerating immediate children."""
    with ExitStack() as stack:
        source = (
            stack.enter_context(windows_folder(path))
            if os.name == "nt"
            else stack.enter_context(directory(path))
        )
        with os.scandir(source) as entries:
            yield entries


def windows_document(path: Path) -> dict[str, bytes]:
    # Only the single-document policy is supported on Windows.
    from .staging import _read

    with windows_folder(path):
        with os.scandir(path) as entries:
            entry = next(entries, None)
            if not entry or entry.name != "SKILL.md" or next(entries, None) is not None:
                raise ConnectorError("unsupported_document_tree")
        return {"SKILL.md": _read(path, "SKILL.md", MAX_FILE)}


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
    if os.name == "nt":
        return windows_document(path)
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
