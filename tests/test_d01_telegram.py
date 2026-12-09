from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from agentcore.api.errors import ApiError
from agentcore.config import Settings
from agentcore.db.connection import Database
from agentcore.identity.accounts import review_registration
from agentcore.identity.bootstrap import bootstrap_admin
from agentcore.identity.models import User
from agentcore.identity.notifications import RegistrationNotice
from agentcore.identity.telegram import (
    WORKER_LOCK,
    Callback,
    Operator,
    TelegramUnavailable,
    Update,
    apply_update,
    callback_decision,
    claim_polling,
    offset,
)
from agentcore.identity.telegram_worker import deliver
from agentcore.main import create_app

OPERATOR = Operator(user_id=101, chat_id=101, site="https://agentcore.example.invalid")
PASSWORD = "synthetic-only fixture credential"


class FixtureBot:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.unavailable = False

    def call(self, operation: str, values: dict) -> dict:
        self.calls.append((operation, values))
        if self.unavailable:
            raise TelegramUnavailable()
        return {"message_id": 321}


def register_pending(url):
    database = Database(url)
    bootstrap_admin(database, "synthetic-owner", PASSWORD)
    app = create_app(Settings(database_url=url, registration_mode="approval_required"))
    with TestClient(app) as client:
        reply = client.post(
            "/api/v1/auth/registration",
            headers={"X-AgentCore-Request": "1"},
            json={
                "username": "synthetic-notice",
                "name": "Synthetic <App>\n Test",
                "password": PASSWORD,
                "confirm_password": PASSWORD,
                "comment": "Synthetic comment to keep private",
            },
        )
        assert reply.status_code == 202
    return database


def callback(nonce, *, action="a", user=101, chat=101, chat_type="private", message=321):
    return {
        "id": "synthetic-callback",
        "from": {"id": user},
        "message": {"message_id": message, "chat": {"id": chat, "type": chat_type}},
        "data": f"{action}:{nonce}",
    }


def test_notice_delivery_valid_callback_replay_and_edit(migrated_db):
    database = register_pending(migrated_db)
    bot, now = FixtureBot(), datetime.now(UTC)
    with database.engine.connect() as connection:
        deliver(connection, bot, OPERATOR, now)
        operation, sent = bot.calls[0]
        assert operation == "sendMessage" and sent["chat_id"] == 101
        assert "Synthetic <App> Test" in sent["text"] and "parse_mode" not in sent
        assert PASSWORD not in sent["text"] and "comment" not in sent["text"]
        nonce = sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"][2:]
        update = Update(update_id=120, callback_query=callback(nonce))
        with database.session.begin() as db:
            assert apply_update(db, update, OPERATOR, now) == (
                "synthetic-callback",
                "Решение сохранено.",
            )
        with database.session.begin() as db:
            assert offset(db) == 121
            assert apply_update(db, update, OPERATOR, now) is None
            repeated = Update(update_id=121, callback_query=callback(nonce, action="r"))
            assert apply_update(db, repeated, OPERATOR, now)[1] == "Решение уже принято."
            assert (
                db.scalars(select(User.status).where(User.username == "synthetic-notice")).one()
                == "active"
            )
        deliver(connection, bot, OPERATOR, now)
        operation, edited = bot.calls[-1]
        assert operation == "editMessageText" and edited["message_id"] == 321
        assert "Одобрена" in edited["text"]
        assert all(
            "callback_data" not in button
            for row in edited["reply_markup"]["inline_keyboard"]
            for button in row
        )
    database.engine.dispose()


def test_unavailable_telegram_preserves_request_and_retry_and_checks_ids(migrated_db):
    database = register_pending(migrated_db)
    bot, now = FixtureBot(), datetime.now(UTC)
    bot.unavailable = True
    with database.engine.connect() as connection:
        deliver(connection, bot, OPERATOR, now)
        deliver(connection, bot, OPERATOR, now + timedelta(seconds=1))
        assert len(bot.calls) == 1
        with database.session() as db:
            notice = db.scalars(select(RegistrationNotice)).one()
            assert notice.attempts == 1 and notice.message_id is None
            assert db.get(User, notice.user_id).status == "pending"
        bot.unavailable = False
        now += timedelta(minutes=1)
        deliver(connection, bot, OPERATOR, now)
        with database.session.begin() as db:
            notice = db.scalars(select(RegistrationNotice)).one()
            for params in (
                {"user": 999},
                {"chat": 999},
                {"chat_type": "group"},
                {"message": 987},
                {"action": "x"},
            ):
                reply = callback_decision(
                    db, Callback.model_validate(callback(notice.nonce, **params)), OPERATOR, now
                )
                assert reply in {"Доступ запрещён.", "Действие недоступно."}
            forged = Callback.model_validate(callback("Z" * 22))
            assert callback_decision(db, forged, OPERATOR, now) == "Действие недоступно."
            expired = Callback.model_validate(callback(notice.nonce))
            assert (
                callback_decision(db, expired, OPERATOR, now + timedelta(days=2))
                == "Действие недоступно."
            )
            rejected = Callback.model_validate(callback(notice.nonce, action="r"))
            assert callback_decision(db, rejected, OPERATOR, now) == "Решение сохранено."
    database.engine.dispose()


def test_polling_lock_and_web_telegram_race(migrated_db):
    database = register_pending(migrated_db)
    now = datetime.now(UTC)
    with database.engine.connect() as first, database.engine.connect() as second:
        assert claim_polling(first)
        assert not claim_polling(second)
        first.execute(text("SELECT pg_advisory_unlock(:lock)"), {"lock": WORKER_LOCK})
        first.commit()
        deliver(first, FixtureBot(), OPERATOR, now)
    with database.session() as db:
        notice = db.scalars(select(RegistrationNotice)).one()
        owner = db.scalar(select(User.id).where(User.is_platform_owner.is_(True)))
    gate = Barrier(2)

    def worker(telegram: bool) -> str:
        gate.wait(timeout=3)
        with database.session.begin() as db:
            if telegram:
                cb = Callback.model_validate(callback(notice.nonce, action="r"))
                return callback_decision(db, cb, OPERATOR, now)
            try:
                review_registration(db, notice.user_id, "active", owner)
            except ApiError as error:
                assert error.status == 409
                return "Решение уже принято."
            return "Решение сохранено."

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(worker, [True, False]))
    assert sorted(results) == sorted(["Решение сохранено.", "Решение уже принято."])
    database.engine.dispose()
