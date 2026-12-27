import sys
from datetime import UTC, datetime
from time import sleep
from typing import Any

from pydantic import ValidationError
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.identity.telegram import (
    Bot,
    Operator,
    TelegramBot,
    TelegramUnavailable,
    Update,
    apply_update,
    claim_polling,
    offset,
    pending_delivery,
    render_notice,
    save_delivery,
)
from agentcore.workspace.notifications import claim_digest
from agentcore.workspace.service_health import write_heartbeat


def deliver_workspace_digest(
    connection: Connection, bot: Bot, operator: Operator, settings: Settings, now: datetime
) -> None:
    with Session(connection) as db, db.begin():
        items = claim_digest(db, settings, now)
    if not items:
        return
    labels = {
        "candidate_review": "Кандидаты на согласовании",
        "native_approval": "Навыки ожидают одобрения",
        "publication_review": "Заявки на публикацию",
        "pipeline_stopped": "Остановленные разработки",
        "budget_exhausted": "Ограничения бюджета",
        "bridge_unavailable": "Назначенные Bridge без подключения",
        "experiment_finished": "Завершённые эксперименты",
        "component_stale": "Компоненты с устаревшим сигналом",
    }
    summary = "\n".join(f"{labels[item.kind]} · {item.count}" for item in items)
    bot.call(
        "sendMessage",
        {
            "chat_id": operator.chat_id,
            "text": f"AgentCore\n{summary}\n{operator.validated_site()}",
            "link_preview_options": {"is_disabled": True},
        },
    )


def deliver(connection: Connection, bot: Bot, operator: Operator, now: datetime) -> None:
    with Session(connection, expire_on_commit=False) as db, db.begin():
        pending = pending_delivery(db, now)
    if pending is None:
        return
    notice, user = pending
    values = render_notice(notice, user, operator, now)
    method = "sendMessage"
    if notice.message_id is not None:
        method = "editMessageText"
        values["message_id"] = notice.message_id
    try:
        result = bot.call(method, values)
        if not isinstance(result, dict) or type(result.get("message_id")) is not int:
            raise TelegramUnavailable()
        message_id = result["message_id"]
    except TelegramUnavailable:
        message_id = None
    with Session(connection) as db, db.begin():
        save_delivery(db, user.id, user.status, now, message_id)


def valid_updates(payload: Any) -> list[Update]:
    updates: list[Update] = []
    if not isinstance(payload, list):
        return updates
    for item in payload[:25]:
        try:
            updates.append(Update.model_validate(item))
        except ValidationError:
            continue
    return sorted(updates, key=lambda update: update.update_id)


def receive(connection: Connection, bot: Bot, operator: Operator) -> None:
    with Session(connection) as db, db.begin():
        cursor = offset(db)
    response = bot.call(
        "getUpdates",
        {"offset": cursor, "timeout": 20, "limit": 25, "allowed_updates": ["callback_query"]},
    )
    for update in valid_updates(response):
        with Session(connection) as db, db.begin():
            answer = apply_update(db, update, operator, datetime.now(UTC))
        if answer:
            try:
                bot.call("answerCallbackQuery", {"callback_query_id": answer[0], "text": answer[1]})
            except TelegramUnavailable:
                continue


def main() -> None:
    settings = Settings()
    if not settings.telegram_enabled:
        return
    if settings.database_url is None or settings.telegram_bot_token is None:
        raise SystemExit("Set the Telegram worker's database and bot credential.")
    try:
        operator = Operator(
            user_id=settings.telegram_admin_user_id or 0,
            chat_id=settings.telegram_admin_chat_id or 0,
            site=settings.telegram_site_origin,
        )
        operator.validated_site()
        bot = TelegramBot(settings.telegram_bot_token)
    except (ValueError, ValidationError):
        raise SystemExit("Invalid Telegram worker configuration.") from None
    database = Database(settings.database_url)
    try:
        with database.engine.connect() as connection:
            if not claim_polling(connection):
                raise SystemExit("Another Telegram notification worker holds the polling lock.")
            connection.commit()
            print('{"event":"telegram.worker_ready"}', flush=True)
            while True:
                try:
                    deliver(connection, bot, operator, datetime.now(UTC))
                    receive(connection, bot, operator)
                    deliver_workspace_digest(connection, bot, operator, settings, datetime.now(UTC))
                    with Session(connection) as db, db.begin():
                        write_heartbeat(db, "telegram", datetime.now(UTC))
                except TelegramUnavailable:
                    print('{"event":"telegram.unavailable"}', file=sys.stderr)
                    sleep(10)
                sleep(1)
    except KeyboardInterrupt:
        pass
    except SQLAlchemyError:
        raise SystemExit("Telegram worker database unavailable.") from None
    finally:
        database.engine.dispose()


if __name__ == "__main__":
    main()
