"""Install the opt-in profile-local Hermes observer from the verified ZIP."""

import json
import shutil
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .common.http import ConnectorError
from .install import MARKER, atomic_write

PLUGIN = "agentcore-observer"
SOURCE = "connector/hermes/observer/"
PLUGIN_SOURCES = (
    "connector/__init__.py",
    "connector/common/__init__.py",
    "connector/common/http.py",
    "connector/common/sanitizer.py",
    "connector/hermes/__init__.py",
    "connector/hermes/observations.py",
    "connector/hermes/agentcore/client.py",
)


def _managed(target: Path) -> dict[str, str]:
    marker = target / MARKER
    if target.is_symlink() or marker.is_symlink() or not marker.is_file():
        raise ConnectorError("existing_unmanaged_observer")
    record = json.loads(marker.read_bytes())
    paths = [item for item in target.rglob("*") if "__pycache__" not in item.parts]
    if any(path.is_symlink() for path in paths) or record != {
        path.relative_to(target).as_posix(): sha256(path.read_bytes()).hexdigest()
        for path in paths
        if path.is_file() and path != marker
    }:
        raise ConnectorError("installed_observer_modified")
    return record


def install_observer(profile: Path, files: dict[str, bytes], *, update: bool) -> None:
    plugins = profile / "plugins"
    if plugins.is_symlink():
        raise ConnectorError("unsafe_observer_directory")
    plugins.mkdir(exist_ok=True)
    target = plugins / PLUGIN
    bundle = {name: files[name] for name in PLUGIN_SOURCES}
    for name in ("plugin.yaml", "__init__.py"):
        bundle[name] = files[SOURCE + name]
    receipt = {name: sha256(value).hexdigest() for name, value in bundle.items()}
    existing = target.exists() or target.is_symlink()
    previous = _managed(target) if existing else None
    if previous != receipt:
        if existing and not update:
            raise ConnectorError("connector_update_required")
        with TemporaryDirectory(dir=plugins) as location:
            staged = Path(location) / PLUGIN
            staged.mkdir()
            for name, content in bundle.items():
                path = staged / name
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(path, content)
            atomic_write(staged / MARKER, json.dumps(receipt).encode())
            backup = Path(location) / "previous"
            if existing:
                target.rename(backup)
            try:
                staged.rename(target)
            except OSError:
                if existing:
                    backup.rename(target)
                raise


def remove_observer(profile: Path) -> None:
    root = profile / "plugins"
    target = root / PLUGIN
    if target.exists() or target.is_symlink():
        if root.is_symlink():
            raise ConnectorError("unsafe_observer_directory")
        _managed(target)
        if not target.resolve().is_relative_to(root.resolve()):
            raise ConnectorError("unsafe_observer_directory")
        shutil.rmtree(target)
