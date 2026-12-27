"""Administrator-issued setup invitations and evidence from authenticated agents."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from agentcore.ai.bridge_provider import permit
from agentcore.ai.models import AgentBridge
from agentcore.ai.scopes import BRIDGE_SCOPES
from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.dependencies import DbSession
from agentcore.db.models import Agent, AuditLog
from agentcore.gateway.limits import rate_limit
from agentcore.gateway.models import AgentConnection, AgentKey, Invitation
from agentcore.gateway.registry import create_invitation
from agentcore.gateway.releases import VERSION, Kind, machine_origin, package_bytes
from agentcore.gateway.routes import AdminRead, AdminWrite, AgentAuth
from agentcore.identity.models import User

router = APIRouter(prefix="/api/v1", tags=["connector setup"])
Scope = Literal["tools:search", "tools:execute", "scripts:submit", "events:write", "skills:submit"]
Role = Literal["builder", "reviewer", "tester"]


def _default_scopes() -> list[Scope]:
    return ["tools:search"]


class SetupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind = "connector"
    name: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
    project_slug: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]*$")
    owner_id: UUID | None = None
    hours: int = Field(default=24, ge=1, le=168)
    scopes: list[Scope] = Field(default_factory=_default_scopes, max_length=5)
    roles: list[Role] = Field(default_factory=list, max_length=3)


class SetupView(BaseModel):
    id: UUID
    kind: str
    name: str
    project: str
    scopes: list[str]
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime
    package_downloaded_at: None = None
    enrolled_at: datetime | None
    agent_id: UUID | None
    configuration_confirmed_at: datetime | None
    heartbeat_at: datetime | None
    diagnostics_completed_at: datetime | None
    connected: bool


class SetupReceipt(BaseModel):
    setup: SetupView
    invitation: str
    instructions: str


class SetupOptions(BaseModel):
    machine_origin: str | None
    connector_version: str
    bridge_available: bool


def _bridge_available(settings: Settings, origin: str | None) -> bool:
    return bool(
        origin
        and urlsplit(origin).hostname in {"127.0.0.1", "::1"}
        and settings.ai_synthetic_mode
        and settings.environment in {"development", "test"}
    )


def _instructions(settings: Settings, body: SetupInput, origin: str) -> str:
    kind, name = body.kind, body.name
    data, filename = package_bytes(settings, kind)
    ca = (
        f"Попроси оператора передать публичный CA отдельно. Проверь SHA-256 файла CA "
        f"{settings.connector_ca_sha256}. Передай путь и хеш через --ca-file и --ca-sha256. "
        "Доверие настраивается только внутри AgentCore Connector."
        if settings.connector_ca_sha256
        else "Проверь TLS системным доверенным хранилищем."
    )
    common = (
        f"Установи AgentCore {kind} {VERSION} для Hermes 0.21.5 и AgentCore API v1. "
        f"Имя регистрации (--name): {json.dumps(name, ensure_ascii=False)}.\n\n"
        f"Скачай {filename} с {origin}/api/v1/connector/releases/{VERSION}/{kind}.\n"
        f"SHA-256 архива: {sha256(data).hexdigest()}\n"
        "Сверь хеш из этой инструкции перед распаковкой и запуском установщика. "
        "Код установки берётся из проверенного архива. "
        f"Машинный API: {origin}. {ca}\n\n"
        "Запусти connector/installers/install.sh на Linux или install.ps1 на Windows. "
        "Передай --archive, --sha256, --origin и выбранный --profile-dir.\n"
    )
    private_invitation = (
        "Приглашение оператор вводит скрыто в терминале после защищённой передачи. "
        "Не проси его в истории чата или промпте.\n"
    )
    if kind == "bridge":
        roles = " ".join(f"--role {role}" for role in body.roles)
        return (
            common
            + "Установи Agent Bridge для синтетических заданий. Выбери новый пустой профиль. "
            "Передай --kind bridge, --state-dir, --hermes-python, --hermes-source, "
            f"--synthetic-provider с согласованным loopback-адресом и {roles}. "
            "Выполни команды enroll, start и diagnose с --kind bridge и тем же --state-dir.\n"
            + private_invitation
        )
    return (
        common + "Установи Hermes Connector для поиска инструментов и разрешённых действий. "
        "Для рабочего подключения используй Linux. В профиле Hermes установи --component client "
        "с согласованным --socket. Доверенный оператор из своей учётной записи "
        "устанавливает --component helper с тем же --socket, приватным --state-dir "
        "и собственным профилем для проверки версии Hermes. "
        "Затем оператор запускает команды enroll --name и start с тем же --state-dir. "
        "Режим --collection manual оператор выбирает только для разрешённых отправок. "
        "Если выдано skills:submit, оставь Skill Exchange в режиме approval. "
        "Согласуй отдельную категорию с оператором. Не отправляй содержимое при установке. "
        "Команды обнаружения запускает оператор в установленном окружении helper. "
        + private_invitation
        + "Оператор проверяет соединение командой diagnose --state-dir <private-state>. "
        "Проверь обнаружение навыка в новом сеансе. "
        "Сохрани настройки Hermes, память и другие skills. "
        "При проблеме сообщи точный код без приглашения или ключа."
    )


def _view(db: DbSession, actor: User, invitation: Invitation) -> SetupView:
    agent = db.get(Agent, invitation.agent_id) if invitation.agent_id else None
    row = db.get(AgentConnection, agent.id) if agent else None
    bridge = (
        db.scalar(select(AgentBridge).where(AgentBridge.agent_id == agent.id))
        if agent and invitation.installation_kind == "bridge"
        else None
    )
    heartbeat = bridge.last_heartbeat if bridge else agent.last_heartbeat_at if agent else None
    confirmed = row.reported_at if row else bridge.last_heartbeat if bridge else None
    now = datetime.now(UTC)
    active_key = (
        db.scalar(
            select(AgentKey.id)
            .where(
                AgentKey.agent_id == agent.id,
                AgentKey.revoked_at.is_(None),
                AgentKey.expires_at > now,
            )
            .limit(1)
        )
        if agent and agent.status == "active"
        else None
    )
    if not actor.is_platform_owner and invitation.owner_id != actor.id:
        raise ApiError(404, "setup_not_found", "Connector setup was not found.")
    return SetupView(
        id=invitation.id,
        kind=invitation.installation_kind or "",
        name=invitation.installation_name or "",
        project=invitation.project_slug,
        scopes=invitation.scopes,
        created_at=invitation.created_at,
        expires_at=invitation.expires_at,
        revoked_at=invitation.revoked_at,
        enrolled_at=invitation.consumed_at,
        agent_id=invitation.agent_id,
        configuration_confirmed_at=confirmed,
        heartbeat_at=heartbeat,
        diagnostics_completed_at=row.diagnostics_at if row else None,
        connected=bool(
            active_key
            and confirmed
            and heartbeat
            and now - heartbeat < timedelta(minutes=3)
            and (invitation.installation_kind != "bridge" or (bridge and bridge.enabled))
        ),
    )


def _owned_setup(db: DbSession, actor: User, identity: UUID, *, lock: bool = False) -> Invitation:
    query = select(Invitation).where(
        Invitation.id == identity, Invitation.installation_kind.is_not(None)
    )
    if not actor.is_platform_owner:
        query = query.where(Invitation.owner_id == actor.id)
    setup = db.scalar(query.with_for_update() if lock else query)
    if setup is None:
        raise ApiError(404, "setup_not_found", "Connector setup was not found.")
    return setup


@router.get("/admin/connector-setups/options")
def options(actor: AdminRead, request: Request) -> SetupOptions:
    settings = request.app.state.settings
    origin = machine_origin(settings)
    return SetupOptions(
        machine_origin=origin,
        connector_version=VERSION,
        bridge_available=_bridge_available(settings, origin),
    )


@router.post("/admin/connector-setups", status_code=201)
def create_setup(
    body: SetupInput, actor: AdminWrite, db: DbSession, request: Request, response: Response
) -> SetupReceipt:
    settings = request.app.state.settings
    origin = machine_origin(settings)
    if origin is None:
        raise ApiError(503, "machine_origin_unavailable", "Machine access has not been configured.")
    owner_id = body.owner_id or actor.user.id
    if owner_id != actor.user.id and not actor.user.is_platform_owner:
        raise ApiError(403, "forbidden", "Only the platform owner can choose another owner.")
    owner = db.get(User, owner_id)
    if owner is None or not owner.can_sign_in:
        raise ApiError(404, "owner_not_found", "Active owner was not found.")
    if body.kind == "bridge":
        if not _bridge_available(settings, origin):
            raise ApiError(
                403, "ai_profile_unverified", "Bridge requires an isolated local contour."
            )
        permit(settings, body.project_slug)
        if not body.roles or len(set(body.roles)) != len(body.roles):
            raise ApiError(422, "invalid_invitation", "Select distinct Bridge roles.")
        scopes = sorted(BRIDGE_SCOPES | {f"ai:role:{role}" for role in body.roles})
    else:
        if body.roles or not body.scopes or len(set(body.scopes)) != len(body.scopes):
            raise ApiError(422, "invalid_invitation", "Select distinct Connector scopes.")
        scopes = list(body.scopes)
    prompt = _instructions(settings, body, origin)
    try:
        invitation, token = create_invitation(
            db, owner_id=owner_id, project_slug=body.project_slug, scopes=scopes, hours=body.hours
        )
    except ValueError:
        raise ApiError(422, "invalid_invitation", "Project or permissions are invalid.") from None
    invitation.installation_kind = body.kind
    invitation.installation_name = body.name
    invitation.installation_protocol = 1
    db.add(
        AuditLog(
            actor_id=actor.user.id,
            action="connector.setup_created",
            details={
                "invitation_id": str(invitation.id),
                "project": invitation.project_slug,
                "kind": body.kind,
            },
        )
    )
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return SetupReceipt(
        setup=_view(db, actor.user, invitation), invitation=token, instructions=prompt
    )


@router.get("/admin/connector-setups/{identity}")
def get_setup(identity: UUID, actor: AdminRead, db: DbSession, response: Response) -> SetupView:
    response.headers["Cache-Control"] = "no-store"
    return _view(db, actor.user, _owned_setup(db, actor.user, identity))


@router.delete("/admin/connector-setups/{identity}", status_code=204)
def revoke_setup(identity: UUID, actor: AdminWrite, db: DbSession) -> None:
    row = _owned_setup(db, actor.user, identity, lock=True)
    if row.consumed_at is not None:
        raise ApiError(409, "invitation_consumed", "Revoke the registered agent key.")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        db.add(
            AuditLog(
                actor_id=actor.user.id,
                action="connector.setup_revoked",
                details={"invitation_id": str(identity)},
            )
        )
        db.commit()


class DiagnosticsReceipt(BaseModel):
    recorded_at: datetime
    scopes: list[str]
    execution: Literal["disabled", "unknown"]


@router.post("/agents/diagnostics")
def record_diagnostics(
    actor: AgentAuth, db: DbSession, request: Request, response: Response
) -> DiagnosticsReceipt:
    rate_limit(db, subject=str(actor.agent.id), action="connector_diagnostics", maximum=12)
    row = db.get(AgentConnection, actor.agent.id)
    if row is None:
        raise ApiError(409, "heartbeat_required", "Send Connector heartbeat first.")
    now = datetime.now(UTC)
    row.diagnostics_at = now
    scopes = sorted(actor.key.scopes)
    mode = request.app.state.settings.execution_mode
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return DiagnosticsReceipt(
        recorded_at=now,
        scopes=scopes,
        execution="disabled" if mode == "disabled" or "tools:execute" not in scopes else "unknown",
    )
