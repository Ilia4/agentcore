"""Privileged local operations restricted to operator-pinned instruction documents."""

from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from ..common.http import ConnectorError
from ..common.skill_header import document
from ..common.skill_tree import content_id, read_skill
from ..common.staging import _read
from .native_install import PIN, install

if TYPE_CHECKING:
    from ..common.helper import Helper


def pinned_profile(state: Path, author: str, identity: UUID, digest: str) -> Path:
    if not PIN.fullmatch(digest):
        raise ConnectorError("skill_install_denied")
    policy = _read(state, "native-pins.txt", 8192).decode("utf-8").splitlines()
    matches = []
    for line in policy:
        prefix, _, rest = line.partition(" ")
        where, _, suffix = rest.rpartition(f" {identity} {digest}")
        if prefix == author and where and not suffix:
            matches.append(Path(where))
    if len(matches) != 1 or not matches[0].is_absolute() or ".." in matches[0].parts:
        raise ConnectorError("skill_install_denied")
    return matches[0]


def discovery_card(helper: "Helper", actor: dict, row: dict) -> dict:
    """Expose reviewed registry metadata separately from local operator consent."""
    card = {k: row[k] for k in ("id", "slug", "revision", "digest", "platform", "runtime_version")}
    compatible = (
        row["platform"] == actor["runtime"] == "hermes"
        and row["runtime_version"] == actor["runtime_version"] == "0.21.5"
    )
    pinned = False
    if compatible:
        try:
            pinned_profile(
                helper.config.credential.parent, actor["id"], UUID(row["id"]), row["digest"]
            )
            pinned = True
        except (OSError, ValueError, ConnectorError):
            pass
    try:
        # Legacy catalog entries carry only a truncated preview. Never pass the body through.
        purpose = document(row["description"]).description
    except ValueError:
        purpose = None
    return dict(
        **card,
        untrusted_description=purpose,
        source="AgentCore published catalog",
        compatible=compatible,
        operator_pin_matched=pinned,
        install_policy="SKILL.md only, no code or extra permissions. Rechecked by reuse_skill.",
    )


def authorized_action(helper: "Helper", operation: str, data: dict) -> dict:
    result = operation == "skill_result"
    if set(data) != ({"id", "digest", "event_id", "outcome"} if result else {"id", "digest"}):
        raise ConnectorError("invalid_skill_request")
    identity = UUID(data["id"])
    digest = data["digest"]
    state = helper.config.credential.parent
    actor = helper.identity(helper.client)
    if actor["runtime"] != "hermes" or actor["runtime_version"] != "0.21.5":
        raise ConnectorError("unsupported_hermes_runtime")
    profile = pinned_profile(state, actor["id"], identity, digest)
    if result and (not helper.config.telemetry or data["outcome"] not in ("success", "failure")):
        raise ConnectorError("native_feedback_denied")
    bundle = helper.client.fetch_native(str(identity), digest)
    if (
        bundle["id"] != str(identity)
        or bundle["digest"] != digest
        or set(bundle["files"]) != {"SKILL.md"}
    ):
        raise ConnectorError("invalid_response")
    doc = document(bundle["files"]["SKILL.md"])
    target = profile / "skills" / f"agentcore-{identity}"
    created = False
    if not result and not target.exists() and not target.is_symlink():
        install(profile, identity, digest, bundle["files"], bundle["checksums"], None)
        created = True
    if content_id(read_skill(target)) != digest:
        raise ConnectorError("local_skill_changed")
    if result:
        return helper.client.native_feedback({**data, "event_id": str(UUID(data["event_id"]))})
    delivery = "disabled"
    if created and helper.config.telemetry:
        try:
            helper.client.native_feedback(
                dict(id=str(identity), digest=digest, event_id=str(uuid4()), outcome="installed")
            )
            delivery = "recorded"
        except ConnectorError:
            delivery = "unconfirmed"
    return dict(
        name=doc.name, id=str(identity), digest=digest, installed=created, telemetry=delivery
    )
