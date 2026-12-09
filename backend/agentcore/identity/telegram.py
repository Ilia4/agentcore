import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr, ValidationError
from sqlalchemy import or_, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.models import Setting
from agentcore.identity.accounts import review_registration
from agentcore.identity.models import User
from agentcore.identity.notifications import RegistrationNotice

CURSOR = "telegram_registration_cursor"
WORKER_LOCK = 1725290084
DELIVERY_ATTEMPTS = 5


class TelegramUnavailable(Exception):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class Bot(Protocol):
    def call(self, operation: str, values: dict[str, Any]) -> Any: ...


class TelegramBot:
    def __init__(self, token: SecretStr) -> None:
        value = token.get_secret_value()
        if not re.fullmatch(r"[0-9]{6,16}:[A-Za-z0-9_-]{30,64}", value):
            raise ValueError("Invalid Telegram credential format.")
        self._root = f"https://api.telegram.org/bot{value}/"
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def call(self, operation: str, values: dict[str, Any]) -> Any:
        request = Request(
            self._root + operation,
            data=json.dumps(values).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=30) as response:
                body = response.read(1048577)
            if len(body) > 1048576:
                raise TelegramUnavailable()
            payload = json.loads(body)
        except (OSError, URLError, ValueError):
            raise TelegramUnavailable() from None
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise TelegramUnavailable()
        return payload.get("result")


class Operator(BaseModel):
    user_id: int = Field(strict=True, gt=0)
    chat_id: int = Field(strict=True, gt=0)
    site: str

    def validated_site(self) -> str:
        address = urlsplit(self.site)
        if (
            address.scheme != "https"
            or not address.hostname
            or address.username is not None
            or address.path not in ("", "/")
            or address.query
            or address.fragment
        ):
            raise ValueError("Use the AgentCore HTTPS origin.")
        return self.site.rstrip("/")


class Sender(BaseModel):
    id: int = Field(strict=True)


class Chat(Sender):
    type: str


class Message(BaseModel):
    message_id: int = Field(strict=True)
    chat: Chat


class Callback(BaseModel):
    id: str
    sender: Sender = Field(alias="from")
    message: Message
    data: str


class Update(BaseModel):
    update_id: int = Field(strict=True, ge=0)
    callback_query: Any = None


def _one_line(value: str) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())


def render_notice(
    notice: RegistrationNotice, user: User, operator: Operator, now: datetime
) -> dict[str, Any]:
    states = {"pending": "Ожидает подтверждения", "active": "Одобрена", "rejected": "Отклонена"}
    lines = [
        "Заявка на доступ к AgentCore",
        f"Имя: {_one_line(user.display_name or user.username)}",
        f"Логин: {user.username}",
        f"Дата: {user.created_at:%d.%m.%Y %H:%M} UTC",
        f"Статус: {states.get(user.status, 'Закрыта')}",
    ]
    buttons: list[list[dict[str, str]]] = []
    if user.status == "pending" and notice.expires_at > now:
        buttons.append(
            [
                {"text": "Одобрить", "callback_data": f"a:{notice.nonce}"},
                {"text": "Отклонить", "callback_data": f"r:{notice.nonce}"},
            ]
        )
    buttons.append(
        [
            {
                "text": "Открыть заявку",
                "url": f"{operator.validated_site()}/#users-access?registration={user.id}",
            }
        ]
    )
    return {
        "chat_id": operator.chat_id,
        "text": "\n".join(lines),
        "reply_markup": {"inline_keyboard": buttons},
    }


def pending_delivery(db: Session, now: datetime) -> tuple[RegistrationNotice, User] | None:
    changed = RegistrationNotice.attempted_state.is_distinct_from(User.status)
    row = db.execute(
        select(RegistrationNotice, User)
        .join(User, RegistrationNotice.user_id == User.id)
        .where(
            RegistrationNotice.sent_state.is_distinct_from(User.status),
            or_(
                changed,
                (RegistrationNotice.attempts < DELIVERY_ATTEMPTS)
                & (RegistrationNotice.next_attempt_at <= now),
            ),
        )
        .order_by(RegistrationNotice.next_attempt_at, RegistrationNotice.user_id)
        .limit(1)
    ).first()
    return (row[0], row[1]) if row is not None else None


def save_delivery(
    db: Session, user_id: UUID, state: str, now: datetime, message_id: int | None
) -> None:
    item = db.get(RegistrationNotice, user_id)
    if item is None:
        return
    item.attempts = item.attempts + 1 if item.attempted_state == state else 1
    item.attempted_state = state
    item.next_attempt_at = now + timedelta(seconds=min(300, 10 * 2**item.attempts))
    if message_id is not None:
        item.message_id = message_id
        item.sent_state = state


def callback_decision(db: Session, callback: Callback, operator: Operator, now: datetime) -> str:
    chat = callback.message.chat
    if (
        callback.sender.id != operator.user_id
        or chat.id != operator.chat_id
        or chat.type != "private"
    ):
        return "Доступ запрещён."
    match = re.fullmatch(r"([ar]):([A-Za-z0-9_-]{22})", callback.data)
    if match is None:
        return "Действие недоступно."
    notice = db.scalar(select(RegistrationNotice).where(RegistrationNotice.nonce == match[2]))
    if (
        notice is None
        or notice.expires_at <= now
        or notice.message_id != callback.message.message_id
    ):
        return "Действие недоступно."
    owner = db.scalar(
        select(User.id)
        .where(
            User.is_platform_owner.is_(True),
            User.is_active.is_(True),
            User.status == "active",
        )
        .limit(1)
    )
    if owner is None:
        return "Действие недоступно."
    decision: Literal["active", "rejected"] = "active" if match[1] == "a" else "rejected"
    try:
        review_registration(db, notice.user_id, decision, owner)
    except ApiError as error:
        if error.code == "registration_already_reviewed":
            return "Решение уже принято."
        raise
    return "Решение сохранено."


def offset(db: Session, now: datetime | None = None) -> int:
    cursor = db.get(Setting, CURSOR)
    if cursor is None:
        return 0
    updated = datetime.fromisoformat(cursor.value["received_at"])
    if (now or datetime.now(UTC)) - updated >= timedelta(days=7):
        return 0
    return int(cursor.value["offset"])


def apply_update(
    db: Session, update: Update, operator: Operator, now: datetime
) -> tuple[str, str] | None:
    if update.update_id < offset(db, now):
        return None
    db.merge(
        Setting(
            key=CURSOR,
            value={"offset": update.update_id + 1, "received_at": now.isoformat()},
        )
    )
    try:
        callback = Callback.model_validate(update.callback_query)
    except ValidationError:
        return None
    if callback.sender.id != operator.user_id or callback.message.chat.id != operator.chat_id:
        return None
    return callback.id, callback_decision(db, callback, operator, now)


def claim_polling(connection: Connection) -> bool:
    return bool(
        connection.scalar(text("SELECT pg_try_advisory_lock(:lock)"), {"lock": WORKER_LOCK})
    )
