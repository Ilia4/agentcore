"""Publish the packaged, versioned Connector and Bridge distributions."""

import json
import re
from datetime import date
from hashlib import sha256
from io import BytesIO
from typing import Literal
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from agentcore.api.errors import ApiError
from agentcore.config import BRIDGE_FILENAME, CONNECTOR_FILENAME, Settings
from agentcore.gateway.routes import AdminRead

router = APIRouter(prefix="/api/v1", tags=["connector packages"])
Kind = Literal["connector", "bridge"]
VERSION = CONNECTOR_FILENAME.removeprefix("agentcore-connector-").removesuffix(".zip")
MAX_BYTES = 2 * 1024 * 1024


class Release(BaseModel):
    kind: Kind
    version: str
    released_on: date
    runtime: dict[str, str | list[str]]
    api_versions: list[str]
    size: int
    sha256: str
    signature: str | None = None
    changelog: list[str]


def machine_origin(settings: Settings) -> str | None:
    value = settings.connector_machine_origin
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or not re.fullmatch(r"[a-z0-9.:-]+", parsed.hostname)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.port == 0
            or any(character in value for character in "?#")
            or any(character.isspace() or ord(character) < 32 for character in value)
        ):
            return None
    except ValueError:
        return None
    return value.rstrip("/")


def package_bytes(settings: Settings, kind: Kind) -> tuple[bytes, str]:
    path, filename = (
        (settings.ai_bridge_archive, BRIDGE_FILENAME)
        if kind == "bridge"
        else (settings.connector_archive, CONNECTOR_FILENAME)
    )
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if not data.startswith(b"PK\x03\x04") or len(data) > MAX_BYTES:
            raise OSError
        return data, filename
    except OSError:
        raise ApiError(
            503, "connector_package_unavailable", "Connector package is unavailable."
        ) from None


def _release(data: bytes, kind: Kind) -> Release:
    try:
        with ZipFile(BytesIO(data)) as archive:
            manifest = archive.getinfo("manifest.json")
            changes = archive.getinfo("connector/CHANGELOG.md")
            if max(manifest.file_size, changes.file_size) > 16_384:
                raise ValueError
            metadata = json.loads(archive.read(manifest))
            section = archive.read(changes).decode().split(f"## {VERSION}\n", 1)[1]
        if metadata["version"] != VERSION or metadata["kind"] != kind:
            raise ValueError
        return Release(
            kind=kind,
            version=VERSION,
            released_on=metadata["released_on"],
            runtime=metadata["runtime"],
            api_versions=metadata["api_versions"],
            size=len(data),
            sha256=sha256(data).hexdigest(),
            changelog=[
                line.removeprefix("- ")
                for line in section.split("\n## ", 1)[0].splitlines()
                if line.startswith("- ")
            ],
        )
    except (ValueError, KeyError, TypeError, IndexError, BadZipFile):
        raise ApiError(
            503, "connector_package_unavailable", "Connector package metadata is unavailable."
        ) from None


@router.get("/admin/connector-releases")
def releases(actor: AdminRead, request: Request) -> list[Release]:
    settings = request.app.state.settings
    kinds: tuple[Kind, ...] = ("connector", "bridge")
    return [_release(package_bytes(settings, kind)[0], kind) for kind in kinds]


@router.get(
    "/connector/releases/{version}/{kind}",
    response_class=Response,
    responses={
        200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def download(version: str, kind: Kind, request: Request) -> Response:
    settings = request.app.state.settings
    if version != VERSION or machine_origin(settings) is None:
        raise ApiError(404, "connector_release_not_found", "Connector release was not found.")
    data, filename = package_bytes(settings, kind)
    release = _release(data, kind)
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Connector-SHA256": release.sha256,
        },
    )
