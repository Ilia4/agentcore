"""Durable, bounded outbox for minimized telemetry only."""

import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from time import time

from .contracts import JsonObject, valid
from .http import ConnectorError
from .sanitizer import BLOCKED

TELEMETRY = frozenset(
    {
        "model.usage",
        "model.session_usage",
        "connector.error",
        "task.started",
        "task.completed",
        "tool.searched",
        "tool.executed",
    }
)
MAX_EVENTS = 128
MAX_BYTES = 192 * 1024
MAX_EVENT = 8192
TTL = 24 * 60 * 60
MAX_ATTEMPTS = 3


class EventBuffer:
    def __init__(
        self,
        path: Path,
        agent_id: str,
        *,
        now: Callable[[], float] = time,
        max_events: int = MAX_EVENTS,
        max_bytes: int = MAX_BYTES,
    ):
        self.path = path
        self.now = now
        self.max_events = max_events
        self.max_bytes = max_bytes
        if path.is_symlink():
            raise ConnectorError("buffer_unavailable")
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        except OSError:
            raise ConnectorError("buffer_unavailable") from None
        else:
            os.close(fd)
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, wire BLOB NOT NULL, "
                "expires REAL NOT NULL, due REAL NOT NULL, tries INTEGER NOT NULL)"
            )
            previous = db.execute("SELECT value FROM metadata WHERE name='agent'").fetchone()
            if previous is not None and previous[0] != agent_id:
                raise ConnectorError("buffer_identity_mismatch")
            db.execute("INSERT OR IGNORE INTO metadata VALUES ('agent', ?)", (agent_id,))

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            db = sqlite3.connect(self.path, timeout=1)
            try:
                db.execute("BEGIN IMMEDIATE")
                yield db
                db.commit()
            finally:
                db.close()
        except sqlite3.Error:
            raise ConnectorError("buffer_unavailable") from None

    @staticmethod
    def _inc(db: sqlite3.Connection, name: str, amount: int = 1) -> None:
        db.execute(
            "INSERT INTO metadata VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value=value+?",
            (name, amount, amount),
        )

    @staticmethod
    def _paused(db: sqlite3.Connection) -> bool:
        return db.execute("SELECT 1 FROM metadata WHERE name='auth_paused'").fetchone() is not None

    def _prune(self, db: sqlite3.Connection, now: float) -> None:
        expired = db.execute("DELETE FROM events WHERE expires <= ?", (now,)).rowcount
        if expired:
            self._inc(db, "expired", expired)
        exhausted = db.execute(
            "DELETE FROM events WHERE tries >= ? AND due <= ?", (MAX_ATTEMPTS, now)
        ).rowcount
        if exhausted:
            self._inc(db, "exhausted", exhausted)

    def enqueue(self, event: JsonObject) -> str:
        # Non-telemetry, request context, and all code are excluded by the closed schema.
        try:
            kind = event.get("type")
            envelope = isinstance(kind, str) and kind in TELEMETRY and valid("event", None, event)
            if not envelope:
                raise ValueError
            wire = json.dumps(
                event, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
            if len(wire) > MAX_EVENT or BLOCKED.search(wire.decode("utf-8")):
                raise ValueError
            occurred = datetime.fromisoformat(event["occurred_at"]).timestamp()
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            with self._transaction() as db:
                self._inc(db, "rejected")
            return "rejected"
        with self._transaction() as db:
            now = self.now()
            self._prune(db, now)
            if self._paused(db):
                self._inc(db, "rejected")
                return "paused"
            if occurred < now - TTL or occurred > now + 300:
                self._inc(db, "expired")
                return "expired"
            previous = db.execute(
                "SELECT wire FROM events WHERE id=?", (event["event_id"],)
            ).fetchone()
            if previous is not None:
                if previous[0] == wire:
                    return "duplicate"
                self._inc(db, "rejected")
                return "conflict"
            count, size = db.execute(
                "SELECT count(*), coalesce(sum(length(wire)), 0) FROM events"
            ).fetchone()
            if count >= self.max_events or size + len(wire) > self.max_bytes:
                self._inc(db, "overflow")
                return "overflow"
            db.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?, 0)",
                (event["event_id"], wire, min(occurred, now) + TTL, now),
            )
            return "queued"

    def pause_auth(self) -> None:
        with self._transaction() as db:
            db.execute("INSERT OR IGNORE INTO metadata VALUES ('auth_paused', 1)")

    def resume_auth(self) -> None:
        with self._transaction() as db:
            db.execute("DELETE FROM metadata WHERE name='auth_paused'")

    def discard(self) -> None:
        with self._transaction() as db:
            dropped = db.execute("DELETE FROM events").rowcount
            if dropped:
                self._inc(db, "policy_discarded", dropped)

    def drain_one(self, send: Callable[[JsonObject], object]) -> str:
        with self._transaction() as db:
            now = self.now()
            self._prune(db, now)
            if self._paused(db):
                return "paused"
            row = db.execute(
                "SELECT id, wire, tries FROM events WHERE due <= ? AND tries < ? "
                "ORDER BY due, rowid LIMIT 1",
                (now, MAX_ATTEMPTS),
            ).fetchone()
            if row is None:
                return "empty"
            identity, wire, tries = row
            # Reserve an attempt before sending. A crash after a successful HTTP request
            # leaves the same bytes and event ID for a bounded retry.
            db.execute(
                "UPDATE events SET tries=tries+1, due=? WHERE id=?",
                (now + 5 * 2**tries, identity),
            )
        try:
            send(json.loads(wire))
        except ConnectorError as error:
            if error.status == 401:
                self.pause_auth()
                return "paused"
            if error.retryable and tries + 1 < MAX_ATTEMPTS:
                return "retry"
            outcome = "exhausted" if error.retryable else "rejected"
        else:
            outcome = "delivered"
        with self._transaction() as db:
            db.execute("DELETE FROM events WHERE id=?", (identity,))
            self._inc(db, outcome)
        return outcome

    def stats(self) -> JsonObject:
        with self._transaction() as db:
            self._prune(db, self.now())
            table = dict(db.execute("SELECT name, value FROM metadata WHERE name != 'agent'"))
            count, size = db.execute(
                "SELECT count(*), coalesce(sum(length(wire)), 0) FROM events"
            ).fetchone()
        return {**table, "queued": count, "bytes": size}
